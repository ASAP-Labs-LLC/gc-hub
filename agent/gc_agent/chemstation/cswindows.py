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
FOCUS_SETTLE_S = 0.25                      # brief settle after restoring/focusing ChemStation
# windows that can't write the table never block (the review of 25a9af7: a tooltip shows
# while the mouse rests on a toolbar button, a dropdown list while a combo box is open):
# tooltips (Win32 and WinForms), dropdown lists, and the GDI+, IME and .NET helpers
IGNORED_CLASS_RE = re.compile(r"tooltips_class32|^ComboLBox$|^GDI\+|^IME$|^MSCTFIME"
                              r"|^\.NET-BroadcastEventWindow", re.I)


class Win:
    """One top-level window: ``hwnd``, ``title``, ``cls``, ``visible``, ``enabled``,
    ``owner`` (the owner window's handle, 0 for none), ``pid``, ``minimized``,
    ``foreground``."""

    __slots__ = ("hwnd", "title", "cls", "visible", "enabled", "owner", "pid",
                 "minimized", "foreground")

    def __init__(self, hwnd, title, cls, visible, enabled, owner=0, pid=0,
                 minimized=False, foreground=False):
        self.hwnd, self.title, self.cls = hwnd, title, cls
        self.visible, self.enabled, self.owner, self.pid = visible, enabled, owner, pid
        self.minimized = bool(minimized)
        self.foreground = bool(foreground)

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
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    query_limited, gw_owner = 0x1000, 4
    fg_hwnd = int(user32.GetForegroundWindow() or 0)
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
        h_int = int(hwnd or 0)
        found.append(Win(h_int, title.value, cls.value,
                         bool(user32.IsWindowVisible(hwnd)), bool(user32.IsWindowEnabled(hwnd)),
                         int(owner or 0), pid.value,
                         minimized=bool(user32.IsIconic(hwnd)),
                         foreground=(h_int != 0 and h_int == fg_hwnd)))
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


def find_main(wins):
    """``(main_win, None)`` when exactly one visible chemmain.exe top-level
    window has "(online)" in its title; else ``(None, reason)``."""
    visible = [w for w in wins if w.visible and not IGNORED_CLASS_RE.search(w.cls or "")]
    mains = [w for w in visible if MAIN_RE.search(w.title or "")]
    if len(mains) != 1:
        return None, ("ChemStation's online main window wasn't found (%d visible ChemStation "
                      "windows have \"(online)\" in their title)" % len(mains))
    return mains[0], None


def blocking(wins):
    """None when ChemStation shows only its online main window, enabled and not
    minimized; else why not, naming the window."""
    visible = [w for w in wins if w.visible and not IGNORED_CLASS_RE.search(w.cls or "")]
    main, why = find_main(wins)
    if main is None:
        return why
    # only the online session's own process: an offline ChemStation is another one
    others = [w for w in visible if w is not main and w.pid == main.pid]
    if others:
        return "%s is open at the PC: close it first" % _words(others[0])
    if not main.enabled:
        return ("ChemStation's main window is disabled (a window or dialog is open at the PC): "
                "close it first")
    if main.minimized:
        return ("ChemStation is minimized on the GC PC: click ChemStation in the taskbar to "
                "bring it to the front, then retry")
    return None


def focus_hwnd(hwnd, minimized=False):
    """Bring ``hwnd`` to the foreground on Windows (restoring it only if
    minimized so a maximized ChemStation window stays maximized). Uses Win32
    window activation calls only — never synthetic keystrokes or mouse input.
    Returns True when ``hwnd`` is the foreground, non-minimized window."""
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetActiveWindow.argtypes = [wintypes.HWND]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.UINT]
    user32.PeekMessageW.argtypes = [
        ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    h = wintypes.HWND(hwnd)
    sw_restore = 9
    if minimized or user32.IsIconic(h):
        user32.ShowWindow(h, sw_restore)
    user32.BringWindowToTop(h)
    user32.SetForegroundWindow(h)
    if int(user32.GetForegroundWindow() or 0) != int(hwnd):
        # AttachThreadInput fails on a worker thread with no Win32 message queue;
        # PeekMessageW(..., PM_NOREMOVE=0) ensures this thread has one first.
        msg_buf = ctypes.create_string_buffer(64)
        user32.PeekMessageW(msg_buf, None, 0, 0, 0)
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = user32.GetWindowThreadProcessId(h, None)
        attached_fg = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
        attached_tgt = bool(tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid
                            and user32.AttachThreadInput(cur_tid, tgt_tid, True))
        try:
            user32.BringWindowToTop(h)
            user32.SetForegroundWindow(h)
            user32.SetActiveWindow(h)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    if int(user32.GetForegroundWindow() or 0) != int(hwnd):
        # Z-order nudge (topmost -> notopmost) raises ChemStation above the browser
        # without leaving it pinned on top, then SwitchToThisWindow requests activation.
        swp_flags = 0x0001 | 0x0002 | 0x0040   # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
        user32.SetWindowPos(h, wintypes.HWND(-1), 0, 0, 0, 0, swp_flags)
        user32.SetWindowPos(h, wintypes.HWND(-2), 0, 0, 0, 0, swp_flags)
        try:
            switch_fn = user32.SwitchToThisWindow
            switch_fn.argtypes = [wintypes.HWND, wintypes.BOOL]
            switch_fn(h, True)
        except AttributeError:
            pass
    return int(user32.GetForegroundWindow() or 0) == int(hwnd) and not bool(user32.IsIconic(h))


def bring_to_front(windows_fn=None, focus_fn=None, sleep_fn=None):
    """Ensure ChemStation's online main window is restored and in the foreground
    before operating on ChemStation (v10.2.1). Never steals focus when a modal
    dialog or Sequence Table window is open. Returns
    ``{"status": ..., "changed": bool, "detail": str | None}``."""
    if windows_fn is None and focus_fn is None and sys.platform != "win32":
        return {"status": "skipped", "changed": False, "detail": None}
    fn = windows_fn or chemstation_windows
    try:
        wins = fn()
    except OSError as exc:
        return {"status": "unavailable", "changed": False,
                "detail": str(getattr(exc, "strerror", None) or exc)}
    dlg = open_dialog(wins)
    if dlg:
        return {"status": "dialog", "changed": False, "detail": dlg}
    main, why = find_main(wins)
    if main is None:
        return {"status": "not_found", "changed": False, "detail": why}
    if not main.minimized and main.foreground:
        return {"status": "already_focused", "changed": False, "detail": None}
    do_focus = focus_fn or focus_hwnd
    ok = bool(do_focus(main.hwnd, minimized=main.minimized))
    if sleep_fn is not None:
        sleep_fn(FOCUS_SETTLE_S)
    try:
        wins2 = fn()
    except OSError:
        wins2 = None
    if wins2 is not None:
        dlg2 = open_dialog(wins2)
        if dlg2:
            return {"status": "dialog", "changed": False, "detail": dlg2}
        main2, why2 = find_main(wins2)
        if main2 is None:
            return {"status": "not_found", "changed": False, "detail": why2}
        if main2.minimized:
            return {"status": "minimized", "changed": False,
                    "detail": ("ChemStation is minimized on the GC PC and could not be restored "
                               "automatically: click ChemStation in the taskbar to bring it to "
                               "the front, then retry")}
        if not main2.foreground and not ok:
            return {"status": "not_foreground", "changed": False,
                    "detail": ("ChemStation is not in focus on the GC PC and could not be "
                               "brought to the front automatically: click ChemStation on the GC "
                               "PC to bring it to the front, then retry")}
        return {"status": "focused", "changed": True, "detail": None}
    if ok:
        return {"status": "focused", "changed": True, "detail": None}
    if main.minimized:
        return {"status": "minimized", "changed": False,
                "detail": ("ChemStation is minimized on the GC PC and could not be restored "
                           "automatically: click ChemStation in the taskbar to bring it to "
                           "the front, then retry")}
    return {"status": "not_foreground", "changed": False,
            "detail": ("ChemStation is not in focus on the GC PC and could not be brought to "
                       "the front automatically: click ChemStation on the GC PC to bring it "
                       "to the front, then retry")}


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
