"""ChemStation's top-level windows, read only (GC-2 on 6d0b69f, finding 6).

With the Sequence Table window open, ChemStation's own processor (CP) still
ran the macro's no-op at once and ``--ready`` said Ready; an analyst's OK in
that window could then write its own table over one the hub had just
written. So before any table write and before RunSequence the agent also
looks at chemmain.exe's top-level windows.

GC-2's capture (2026-12-07, read only, each window opened and closed with
Cancel): with nothing open, 29 chemmain.exe top-level windows, one visible,
the main one: class ``WindowsForms10.Window.8.app.0.378734a``, title
``D7096 (online): Method and Run Control `` (a trailing space), enabled. With
Sequence > Sequence Table open: a visible ``#32770`` titled ``Sequence Table:
D7096``, and the main window disabled (modal). RunControl > Sample Info: the
same (``Sample Info: D7096``). The other 28 are invisible (tooltips,
ComboLBox, Afx:*, CP OutputListWindow, APGDDEAPP, IME, GDI+, .NET broadcast).

The rule (``blocking``): ready only when exactly one visible chemmain.exe
top-level window has "(online)" in its title (the main window), it is
enabled, and no other chemmain.exe top-level window is visible. Its words
name the window: "the Sequence Table window is open at the PC: close it
first". The constants below are the rule's only inputs, so data from GC-2
tunes it here.

Only EnumWindows, IsWindowVisible, IsWindowEnabled, GetWindowTextW,
GetClassNameW, GetWindow(GW_OWNER) and the process image name are used: no
screen rectangles, no DPI (v9.4's command-line box finder was flaky there),
nothing sent to any window. Stdlib only (ctypes), Python 3.9."""
from __future__ import annotations

import os
import re
import sys

IMAGE = "chemmain.exe"                    # ChemStation's process
MAIN_RE = re.compile(r"\(online\)", re.I)  # the online session's main window's title
# windows that can't write the table never block (the review of 25a9af7: a tooltip shows
# while the mouse rests on a toolbar button, a dropdown list while a combo box is open):
# tooltips (Win32 and WinForms), dropdown lists, and the GDI+, IME and .NET helpers
IGNORED_CLASS_RE = re.compile(r"tooltips_class32|^ComboLBox$|^GDI\+|^IME$|^MSCTFIME"
                              r"|^\.NET-BroadcastEventWindow", re.I)


class Win:
    """One top-level window: ``hwnd``, ``title``, ``cls``, ``visible``, ``enabled``,
    ``owner`` (the owner window's handle, 0 for none), ``pid``."""

    __slots__ = ("hwnd", "title", "cls", "visible", "enabled", "owner", "pid")

    def __init__(self, hwnd, title, cls, visible, enabled, owner=0, pid=0):
        self.hwnd, self.title, self.cls = hwnd, title, cls
        self.visible, self.enabled, self.owner, self.pid = visible, enabled, owner, pid

    def __repr__(self):
        return "Win(%r, %r, visible=%s, enabled=%s)" % (self.title, self.cls, self.visible,
                                                       self.enabled)


class WindowsUnavailable(OSError):
    """The windows couldn't be listed (not Windows, or an API call failed)."""


def chemstation_windows():
    """chemmain.exe's top-level windows, in EnumWindows order (read only)."""
    if sys.platform != "win32":
        raise WindowsUnavailable("ChemStation's windows can only be listed on Windows")
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    query_limited, gw_owner = 0x1000, 4
    images = {}

    def image(pid):
        if pid not in images:
            name = ""
            h = kernel32.OpenProcess(query_limited, False, pid)
            if h:
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(len(buf))
                    if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        name = os.path.basename(buf.value)
                finally:
                    kernel32.CloseHandle(h)
            images[pid] = name
        return images[pid]

    found = []

    def each(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if image(pid.value).lower() != IMAGE:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, title, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        owner = user32.GetWindow(hwnd, gw_owner)
        found.append(Win(int(hwnd or 0), title.value, cls.value,
                         bool(user32.IsWindowVisible(hwnd)), bool(user32.IsWindowEnabled(hwnd)),
                         int(owner or 0), pid.value))
        return True

    if not user32.EnumWindows(enum_proc(each), 0):
        raise WindowsUnavailable("EnumWindows failed (error %d)" % ctypes.get_last_error())
    return found


list_windows = chemstation_windows      # the real one (tests replace chemstation_windows)


def _words(w):
    """'Sequence Table: D7096' -> 'the Sequence Table window'; no title: its class."""
    t = (w.title or "").strip()
    if not t:
        return "a window with no title (class %s)" % w.cls
    return "the %s window" % (t.split(":", 1)[0].strip() if ":" in t else t)


def blocking(wins):
    """None when ChemStation shows only its online main window, enabled; else why
    not, naming the window."""
    visible = [w for w in wins if w.visible and not IGNORED_CLASS_RE.search(w.cls or "")]
    mains = [w for w in visible if MAIN_RE.search(w.title or "")]
    if len(mains) != 1:
        return ("ChemStation's online main window wasn't found (%d visible ChemStation windows "
                "have \"(online)\" in their title)" % len(mains))
    main = mains[0]
    # only the online session's own process: an offline ChemStation is another one
    others = [w for w in visible if w is not main and w.pid == main.pid]
    if others:
        return "%s is open at the PC: close it first" % _words(others[0])
    if not main.enabled:
        return ("ChemStation's main window is disabled (a window or dialog is open at the PC): "
                "close it first")
    return None


def open_dialog(wins):
    """None unless ChemStation's online main window is visible AND either another
    visible window of the same process is open or the main window is disabled (a
    modal dialog). Unlike ``blocking``, a missing or minimized main window is not
    a modal dialog."""
    visible = [w for w in wins if w.visible and not IGNORED_CLASS_RE.search(w.cls or "")]
    mains = [w for w in visible if MAIN_RE.search(w.title or "")]
    if len(mains) != 1:
        return None
    main = mains[0]
    others = [w for w in visible if w is not main and w.pid == main.pid]
    if others:
        return "%s is open at the PC: close it first" % _words(others[0])
    if not main.enabled:
        return ("ChemStation's main window is disabled (a window or dialog is open at the PC): "
                "close it first")
    return None


def describe(wins):
    """``--windows``' lines: every chemmain.exe top-level window, visible ones first."""
    out = ["ChemStation's top-level windows (%s): %d, %d visible" % (
        IMAGE, len(wins), sum(1 for w in wins if w.visible))]
    for w in sorted(wins, key=lambda w: not w.visible):
        out.append("  %-9s %-9s %-40s owner %-10s %r" % (
            "visible" if w.visible else "hidden", "enabled" if w.enabled else "disabled",
            w.cls, "0x%X" % w.owner if w.owner else "none", w.title))
    why = blocking(wins)
    out.append("The rule: %s." % ("ready (only ChemStation's online main window, enabled)"
                                  if why is None else "not ready - " + why))
    return out
