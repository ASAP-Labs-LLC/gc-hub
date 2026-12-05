"""The Win32 calls behind the command-line transport (v9.4, spec §27), as a
small seam: ``Win32`` is the interface ``cmdline.CmdLine`` uses; ``RealWin32``
does it with ctypes on Windows (user32/kernel32, loaded only when made);
tests use ``tests/fakes/fake_cmdline.FakeWin32``.

Reads (``top_windows``, ``children``, ``class_name``, ``title``, ``rect``,
``visible``, ``iconic``, ``exe``) send no window message to ChemStation
(GetWindowTextW reads another process's caption without one). The three
messages (``get_text``, ``set_text`` through SendMessageTimeoutW with
SMTO_ABORTIFHUNG, and ``post_enter``: WM_KEYDOWN/WM_CHAR/WM_KEYUP VK_RETURN
posted) go to the one box ``CmdLine`` found, and RealWin32 refuses any
window whose class is ChemStation's command processor's (CpWndClass,
CpDDEWndClass, ...)."""
from __future__ import annotations

import sys

WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH = 0x000C, 0x000D, 0x000E
WM_KEYDOWN, WM_KEYUP, WM_CHAR, VK_RETURN = 0x0100, 0x0101, 0x0102, 0x0D
SMTO_ABORTIFHUNG = 0x0002
ENTER_LPARAMS = (0x001C0001, 0x001C0001, 0xC01C0001)     # scan code 0x1C, as a real key
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TEXT_MAX = 1024
FORBIDDEN_CLASS_PREFIX = "Cp"                          # CpWndClass, CpDDEWndClass, CpCmdWndClass...


class Win32:
    """What CmdLine needs from Windows (documented in the module)."""

    def top_windows(self):
        raise NotImplementedError

    def children(self, hwnd):
        raise NotImplementedError

    def class_name(self, hwnd):
        raise NotImplementedError

    def title(self, hwnd):
        raise NotImplementedError

    def rect(self, hwnd):
        raise NotImplementedError

    def visible(self, hwnd):
        raise NotImplementedError

    def iconic(self, hwnd):
        raise NotImplementedError

    def enabled(self, hwnd):
        """False while a modal dialog has disabled the window."""
        raise NotImplementedError

    def exe(self, hwnd):
        """The owning process's file name, lower case ('' when unknown)."""
        raise NotImplementedError

    def get_text(self, hwnd, timeout_ms=1000):
        """The box's text, or None when it did not answer in time."""
        raise NotImplementedError

    def set_text(self, hwnd, text, timeout_ms=1000):
        """True when the box took the text."""
        raise NotImplementedError

    def post_enter(self, hwnd):
        raise NotImplementedError


class NotWindows(Exception):
    """This PC is not Windows: there is no ChemStation window to find."""


class RealWin32(Win32):
    def __init__(self):
        if sys.platform != "win32":
            raise NotWindows("this PC isn't Windows")
        import ctypes
        import ctypes.wintypes as w
        self.ct, self.w = ctypes, w
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        u.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                          ctypes.POINTER(ctypes.c_size_t)]
        u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.PostMessageW.restype = w.BOOL
        u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        u.IsWindowVisible.argtypes = [w.HWND]
        u.IsIconic.argtypes = [w.HWND]
        u.IsWindowEnabled.argtypes = [w.HWND]
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        k.OpenProcess.restype = w.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR,
                                                 ctypes.POINTER(w.DWORD)]
        self.u, self.k = u, k
        self._enum = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def _collect(self, fn, *args):
        out = []

        def each(h, _l):
            out.append(h)
            return True
        cb = self._enum(each)
        fn(*(args + (cb, 0)))
        return out

    def top_windows(self):
        return self._collect(self.u.EnumWindows)

    def children(self, hwnd):
        return self._collect(self.u.EnumChildWindows, hwnd)

    def class_name(self, hwnd):
        b = self.ct.create_unicode_buffer(256)
        self.u.GetClassNameW(hwnd, b, 256)
        return b.value

    def title(self, hwnd):
        b = self.ct.create_unicode_buffer(300)
        self.u.GetWindowTextW(hwnd, b, 300)
        return b.value

    def rect(self, hwnd):
        r = self.w.RECT()
        self.u.GetWindowRect(hwnd, self.ct.byref(r))
        return (r.left, r.top, r.right, r.bottom)

    def visible(self, hwnd):
        return bool(self.u.IsWindowVisible(hwnd))

    def iconic(self, hwnd):
        return bool(self.u.IsIconic(hwnd))

    def enabled(self, hwnd):
        return bool(self.u.IsWindowEnabled(hwnd))

    def exe(self, hwnd):
        pid = self.w.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, self.ct.byref(pid))
        h = self.k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return ""
        try:
            b = self.ct.create_unicode_buffer(520)
            n = self.w.DWORD(520)
            if not self.k.QueryFullProcessImageNameW(h, 0, b, self.ct.byref(n)):
                return ""
            return b.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        finally:
            self.k.CloseHandle(h)

    def _guard(self, hwnd):
        if self.class_name(hwnd).startswith(FORBIDDEN_CLASS_PREFIX):
            raise RuntimeError("refusing to message ChemStation's command processor window")

    def _smt(self, hwnd, msg, wparam, lparam, timeout_ms):
        res = self.ct.c_size_t()
        ok = self.u.SendMessageTimeoutW(hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG,
                                        int(timeout_ms), self.ct.byref(res))
        return (res.value if ok else None)

    def get_text(self, hwnd, timeout_ms=1000):
        self._guard(hwnd)
        n = self._smt(hwnd, WM_GETTEXTLENGTH, 0, 0, timeout_ms)
        if n is None:
            return None
        b = self.ct.create_unicode_buffer(min(n, TEXT_MAX) + 1)
        got = self._smt(hwnd, WM_GETTEXT, len(b), self.ct.addressof(b), timeout_ms)
        return None if got is None else b.value

    def set_text(self, hwnd, text, timeout_ms=1000):
        self._guard(hwnd)
        b = self.ct.create_unicode_buffer(text)
        return self._smt(hwnd, WM_SETTEXT, 0, self.ct.addressof(b), timeout_ms) is not None

    def post_enter(self, hwnd):
        self._guard(hwnd)
        ok = True
        for msg, lp in zip((WM_KEYDOWN, WM_CHAR, WM_KEYUP), ENTER_LPARAMS):
            ok = bool(self.u.PostMessageW(hwnd, msg, VK_RETURN, lp)) and ok
        return ok
