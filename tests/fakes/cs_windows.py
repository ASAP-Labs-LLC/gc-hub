"""ChemStation's top-level windows as GC-2 showed them (2026-12-07, read only):
29 chemmain.exe windows, one visible (the online main window); a dialog
such as Sequence Table or Sample Info is a visible #32770 and disables the
main window. ``FakeWindows()`` is what a test's ChemStation shows;
``open(title)`` and ``close()`` are the person at the PC."""
from __future__ import annotations

from gc_agent.chemstation.cswindows import Win

MAIN_CLS = "WindowsForms10.Window.8.app.0.378734a"
MAIN_TITLE = "D7096 (online): Method and Run Control "
HIDDEN = [("tooltips_class32", ""), ("ComboLBox", ""), ("Afx:00400000:0", ""),
          ("CP OutputListWindow", "CP OutputListWindow"), ("APGDDEAPP", "hpcore22440"),
          ("IME", "Default IME"), ("GDI+ Hook Window Class", "GDI+ Window (chemmain.exe)"),
          (".NET-BroadcastEventWindow.4.0.0.0.2bf8098.0", ".NET-BroadcastEventWindow")]


class FakeWindows:
    def __init__(self, main_title=MAIN_TITLE, minimized=False, foreground=True):
        self.main = Win(0x10010, main_title, MAIN_CLS, True, True, 0, 4242,
                        minimized=minimized, foreground=foreground)
        self.hidden = [Win(0x20000 + i, title, cls, False, True, 0, 4242)
                       for i, (cls, title) in enumerate(HIDDEN)]
        self.dialogs = []
        self.reads = 0
        self.focus_calls = []

    def __call__(self):
        self.reads += 1
        return [self.main] + self.dialogs + self.hidden

    def open(self, title, cls="#32770", modal=True):
        self.dialogs.append(Win(0x30000 + len(self.dialogs), title, cls, True, True,
                                self.main.hwnd, 4242))
        if modal:
            self.main.enabled = False

    def close(self):
        self.dialogs = []
        self.main.enabled = True

    def make_focus(self, succeed=True):
        """Return a focus_fn(hwnd, minimized=False) for testing bring_to_front."""
        def _focus(hwnd, minimized=False):
            self.focus_calls.append((hwnd, bool(minimized)))
            if succeed and hwnd == self.main.hwnd:
                self.main.minimized = False
                self.main.foreground = True
                return True
            return False
        return _focus
