"""Tray icon (pystray + Pillow, both optional: without them the agent runs
headless and says so in the log).

Colours: green healthy, amber hub unreachable, red auth or config error,
grey paused. Menu: status lines (version, state, queued, rejected, last
sent, mirror seq, the ChemStation bridge when on, last error), Open hub, Open
log, Settings…, Pause/Resume, Allow remote control (only while the bridge is
on; it writes agent.json chemstation.control_enabled through the agent's
tray-only actions), Retry rejected, Restart, Quit.

v9.5 (spec §28): a status line for the GC Hub macro ("ChemStation macro:
running / installed, restart ChemStation once / not installed / ..."),
"Install the GC Hub macro into ChemStation…" (a confirm dialog in plain
words naming what changes: the installer's own dry run, then the result),
"Remove the GC Hub macro", and "Why is remote control locked?" (the hub's
Help page, at the entry for the macro's state). The installer finds
ChemStation by itself.

v9.3 (spec §26): while remote control is locked
(``chemstation.rules.BRIDGE_LOCKED``, read at call time; the snapshot's
``remote_control_locked``) the remote control item is always shown, greyed
out and unchecked, as "Remote control: locked (not available yet)", and a
click sends nothing (core ignores an allow while locked too). Once unlocked
it is "Allow remote control" as above. The menu's callables ask the pure
``remote_control_*`` functions.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from .chemstation import macrostate
from .chemstation import rules as cs_rules

log = logging.getLogger("gc_agent.tray")

COLOURS = {
    "green": (46, 160, 67),
    "amber": (230, 160, 0),
    "red": (200, 40, 40),
    "grey": (140, 140, 140),
}
_STATE_COLOUR = {
    "idle": "green", "sending": "green", "hub-unreachable": "amber",
    "auth-error": "red", "config-error": "red", "paused": "grey",
}
STATUS_LINES = 8
REMOTE_CONTROL_LABEL = "Allow remote control"
REMOTE_CONTROL_LOCKED_LABEL = "Remote control: locked (not available yet)"


def tray_colour(state):
    return _STATE_COLOUR.get(state, "red")


def cs_status_line(snap):
    """One line about the ChemStation bridge (v9.1: or reading its log), or
    None while both are off."""
    if snap.get("log_enabled") and not snap.get("chemstation_enabled"):
        b = snap.get("chemstation") or {}
        parts = ["ChemStation log: %s" % (b.get("bridge") or "-")]
        if b.get("acq_status"):
            ready = (" (ready)" if b["acq_status"] == "PRERUN" and b.get("sequence_on") != 1
                     else "")
            parts.append(str(b["acq_status"]) + ready)
        elif b.get("detail"):
            parts.append(str(b["detail"]))
        return ", ".join(parts)
    if not snap.get("chemstation_enabled"):
        return None
    b = snap.get("chemstation") or {}
    parts = ["ChemStation: %s" % (b.get("bridge") or "-")]
    if b.get("acq_status"):
        parts.append(str(b["acq_status"]))
    r = b.get("run")
    if isinstance(r, dict):
        parts.append("run %s %s" % (r.get("id"), r.get("state")))
    parts.append("remote control %s" % ("on" if snap.get("control_enabled") else "off"))
    return ", ".join(parts)


def macro_status_line(snap):
    """v9.5: "ChemStation macro: <state>", or None while the log isn't read."""
    b = snap.get("chemstation") or {}
    state = b.get("macro")
    if not snap.get("log_enabled") or state not in macrostate.WORDS:
        return None
    line = "ChemStation macro: %s" % macrostate.WORDS[state]
    detail = b.get("macro_detail")
    if state in ("stopped", "stale", "not-installed") and detail:
        line += " (%s)" % (detail if len(detail) <= 60 else detail[:57] + "...")
    return line


def install_item_visible(snap):
    """Install in the menu: the log bridge runs and an admin allowed installing
    on this GC in the hub (stage-2 review: off by default). The person clicking
    the item is the one at the PC, so nothing else is asked."""
    return bool(snap.get("log_enabled")) and snap.get("macro_install_allowed") is True


def remove_item_visible(snap):
    """Remove in the menu: whenever the macro is (or may be) installed, switch or
    not (the re-review: removing is the safe direction)."""
    state = (snap.get("chemstation") or {}).get("macro")
    return bool(snap.get("log_enabled")) and state in macrostate.WORDS and \
        state != "not-installed"


def help_url(snap):
    """The hub's Help page at the entry for the macro's state, or None."""
    hub = (snap.get("hub_url") or "").rstrip("/")
    if not hub:
        return None
    state = (snap.get("chemstation") or {}).get("macro")
    return "%s/help#%s" % (hub, macrostate.HELP_ANCHOR.get(state, "lock-remote-control"))


def install_prompt(found, mailbox, version):
    """The confirm dialog's words: what installing would change (the dry run)."""
    from .chemstation import macrosetup
    return "\n".join(["Install the GC Hub macro into ChemStation?", ""]
                     + macrosetup.check_lines(found, mailbox, version)
                     + ["", "Afterwards, restart ChemStation once."])


def remove_prompt(found):
    core = found.core if found is not None and found.core else "ChemStation's CORE folder"
    return ("Remove the GC Hub macro from ChemStation?\n\nOnly the GC Hub lines are taken out "
            "of user.mac (after a backup), and GC Hub's gchub.mac is removed from %s. "
            "Afterwards, restart ChemStation once." % core)


def remote_control_locked(snap):
    """Remote control is locked: the snapshot's ``remote_control_locked``,
    else ``chemstation.rules.BRIDGE_LOCKED`` as it is now."""
    v = snap.get("remote_control_locked")
    return bool(cs_rules.BRIDGE_LOCKED if v is None else v)


def remote_control_label(snap):
    return REMOTE_CONTROL_LOCKED_LABEL if remote_control_locked(snap) else REMOTE_CONTROL_LABEL


def remote_control_visible(snap):
    """Always while locked (greyed out); else while the bridge or (v9.4) the
    log bridge with ChemStation's command line is on."""
    return (remote_control_locked(snap) or bool(snap.get("chemstation_enabled"))
            or bool(snap.get("log_enabled")))


def remote_control_enabled(snap):
    """Greyed out while locked."""
    return not remote_control_locked(snap)


def remote_control_checked(snap):
    return not remote_control_locked(snap) and bool(snap.get("control_enabled"))


def remote_control_action(snap):
    """The core action the Allow remote control item sends (tray only), or
    None while locked (a click does nothing)."""
    if remote_control_locked(snap):
        return None
    return "deny-remote-control" if snap.get("control_enabled") else "allow-remote-control"


def status_lines(snap):
    lines = [
        "GC agent %s: %s" % (snap.get("version"), snap.get("state")),
        "Queued: %d" % snap.get("queued", 0),
        "Rejected: %d" % snap.get("rejected", 0),
        "Last sent: %s" % (snap.get("last_sent") or "-"),
        "Mirror seq: %d" % snap.get("mirror_seq", 0),
    ]
    cs_line = cs_status_line(snap)
    if cs_line:
        lines.append(cs_line)
    macro_line = macro_status_line(snap)
    if macro_line:
        lines.append(macro_line)
    if snap.get("last_error"):
        err = str(snap["last_error"])
        lines.append("Error: " + (err if len(err) <= 90 else err[:87] + "..."))
    return lines


def pause_label(snap):
    return "Resume" if snap.get("paused") else "Pause"


def make_image(colour):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=COLOURS[colour] + (255,), outline=(255, 255, 255, 255), width=3)
    d.text((22, 20), "GC", fill=(255, 255, 255, 255))
    return img


def _open_path(path):  # pragma: no cover - desktop only
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        webbrowser.open(Path(path).resolve().as_uri())


def _ask(text, title="GC agent"):  # pragma: no cover - a Windows dialog
    """Yes/No in a Windows message box (the agent's own dialog, never ChemStation's)."""
    import ctypes
    return ctypes.windll.user32.MessageBoxW(None, text, title, 0x4 | 0x20 | 0x40000) == 6


def _tell(text, title="GC agent"):  # pragma: no cover - a Windows dialog
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x0 | 0x40 | 0x40000)


def _install_macro(agent, root, locate=None, ask=None, tell=None, mailbox=None):
    """The tray's Install: locate, ask (the dry run's words), install. A user.mac
    edited while the dialog was up is refused by macroinstall (nothing written)."""
    from .chemstation import macroinstall, macrosetup
    ask, tell = ask or _ask, tell or _tell
    found = (locate or macroinstall.locate)()
    mailbox = mailbox or str(Path(root) / "cs-mailbox")
    version = agent.snapshot().get("version") or "dev"
    if found.problem:
        tell("The GC Hub macro can't be installed: %s." % found.problem)
        return
    if not ask(install_prompt(found, mailbox, version)):
        return
    try:
        # the mailbox as ChemStation names it, and where it is on this PC (the agent's own
        # folder: the same on the GC PC, but never a C:\Users\... a test can't make)
        lines = macrosetup.install_lines(found, mailbox, version,
                                         local_mailbox=str(Path(root) / "cs-mailbox"))
    except (macroinstall.InstallError, OSError) as exc:
        tell("The GC Hub macro wasn't installed: %s" % getattr(exc, "reason", exc))
        return
    agent.request("macro-refresh")
    tell("\n".join(lines))


def _remove_macro(agent, locate=None, ask=None, tell=None):
    from .chemstation import macroinstall, macrosetup
    ask, tell = ask or _ask, tell or _tell
    found = (locate or macroinstall.locate)()
    if not ask(remove_prompt(found)):
        return
    try:
        lines = macrosetup.remove_lines(found)
    except (macroinstall.InstallError, OSError) as exc:
        tell("The GC Hub macro wasn't removed: %s" % getattr(exc, "reason", exc))
        return
    agent.request("macro-refresh")
    tell("\n".join(lines))


def run_with_tray(agent, agent_main, root):  # pragma: no cover - needs a desktop session
    """Run the agent loop in a thread and the tray in this (main) thread.
    Returns the agent's exit code."""
    try:
        import pystray
        from pystray import Menu, MenuItem as Item
        make_image("green")
    except Exception as exc:
        log.warning("tray unavailable (%s); running headless", exc)
        return agent.run()

    stop = threading.Event()
    result = {"code": None}

    def loop():
        result["code"] = agent.run(stop)
        try:
            icon.stop()
        except Exception:
            pass

    def status_item(i):
        return Item(lambda _item: (status_lines(agent.snapshot()) + [""] * STATUS_LINES)[i],
                    lambda _icon, _item: None, enabled=False,
                    visible=lambda _item: bool((status_lines(agent.snapshot())
                                                + [""] * STATUS_LINES)[i]))

    def open_hub(_icon, _item):
        url = agent.snapshot().get("hub_url")
        if url:
            webbrowser.open(url)

    def open_log(_icon, _item):
        _open_path(agent.snapshot()["log"])

    def settings(_icon, _item):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen([sys.executable, agent_main, "--root", root, "--settings"],
                         creationflags=flags)

    def toggle_pause(_icon, _item):
        agent.request("resume" if agent.snapshot().get("paused") else "pause")

    def toggle_remote_control(_icon, _item):
        action = remote_control_action(agent.snapshot())
        if action:
            agent.request(action)

    def install_visible(_item):
        return install_item_visible(agent.snapshot())

    def remove_visible(_item):
        return remove_item_visible(agent.snapshot())

    def install_macro(_icon, _item):
        threading.Thread(target=_install_macro, args=(agent, root), daemon=True).start()

    def remove_macro(_icon, _item):
        threading.Thread(target=_remove_macro, args=(agent,), daemon=True).start()

    def open_help(_icon, _item):
        url = help_url(agent.snapshot())
        if url:
            webbrowser.open(url)

    menu = Menu(
        *[status_item(i) for i in range(STATUS_LINES)],
        Menu.SEPARATOR,
        Item("Open hub", open_hub),
        Item("Open log", open_log),
        Item("Settings…", settings),
        Item(lambda _item: pause_label(agent.snapshot()), toggle_pause),
        Item(lambda _item: remote_control_label(agent.snapshot()), toggle_remote_control,
             enabled=lambda _item: remote_control_enabled(agent.snapshot()),
             checked=lambda _item: remote_control_checked(agent.snapshot()),
             visible=lambda _item: remote_control_visible(agent.snapshot())),
        Item("Install the GC Hub macro into ChemStation…", install_macro,
             visible=install_visible),
        Item("Remove the GC Hub macro", remove_macro, visible=remove_visible),
        Item("Why is remote control locked?", open_help,
             visible=lambda _item: bool(agent.snapshot().get("log_enabled"))
             and (agent.snapshot().get("chemstation") or {}).get("macro") != "ok"),
        Item("Retry rejected", lambda _i, _t: agent.request("retry-rejected")),
        Item("Restart", lambda _i, _t: agent.request("restart")),
        Item("Quit", lambda _i, _t: agent.request("quit")),
    )
    icon = pystray.Icon("gc-agent", make_image("green"), "GC agent", menu)

    def refresh():
        last = None
        while not stop.wait(2.0):
            snap = agent.snapshot()
            colour = tray_colour(snap["state"])
            if colour != last:
                icon.icon = make_image(colour)
                last = colour
            icon.title = ("GC agent %s: %s, %d queued" % (snap["version"], snap["state"],
                                                          snap["queued"]))[:127]
            try:
                icon.update_menu()
            except Exception:
                pass

    worker = threading.Thread(target=loop, name="gc-agent-loop", daemon=True)
    worker.start()
    threading.Thread(target=refresh, name="gc-agent-tray", daemon=True).start()
    icon.run()
    stop.set()
    worker.join(timeout=30)
    return result["code"] if result["code"] is not None else 0
