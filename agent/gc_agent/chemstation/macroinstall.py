"""The GC Hub macro's installer (v9.5, spec §28). Stdlib only, Python 3.9.

Ryan: "make an installer that does the detecting and installing itself, no
one is going to find out where chem32 is and all that. make it easy".

``render_macro`` makes the copy of ``macro/gchub.mac`` that goes into
ChemStation: the template with its settings block filled in (the mailbox
folder, the probe's time limit, the kind, the agent's version) and a
versioned header line; nothing else in the macro changes."""
from __future__ import annotations

import os
import re

PROTOCOL = 1
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "macro", "gchub.mac")
SETTINGS_BEGIN = "  ! --- settings: written by the GC Hub installer, never edited by hand ---"
SETTINGS_END = "  ! --- end settings ---"
PROTOCOL_LINE = "! gchub.mac protocol %d" % PROTOCOL
# a folder a ChemStation string holds as it is: a drive, then letters, digits,
# space and _ . - \ ( ) only (no quote, no ; : !, nothing outside plain ASCII)
MAILBOX_RE = re.compile(r"[A-Za-z]:\\[A-Za-z0-9 _.\-\\()]{1,160}")
VERSION_RE = re.compile(r"[A-Za-z0-9._+\-]{1,32}")
KINDS = ("installed", "probe")
MAX_MINUTES = 1440


class InstallError(Exception):
    """Refused, with the reason in plain words; nothing was changed."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def template_bytes():
    with open(TEMPLATE, "rb") as fh:
        return fh.read()


def mailbox_ok(path):
    """The mailbox folder as the macro will name it (no trailing backslash),
    or InstallError when a macro string can't hold it."""
    p = (path or "").rstrip("\\")
    if not isinstance(path, str) or MAILBOX_RE.fullmatch(p) is None or "\\\\" in p:
        raise InstallError("the mailbox folder %r can't be named in a ChemStation macro (it needs a "
                           "drive letter and only letters, digits, spaces and _ . - ( ) in it)"
                           % (path,))
    return p


def render_macro(mailbox, kind="installed", max_minutes=0, version="dev"):
    """The macro's bytes (ASCII, CRLF) with the settings block filled in."""
    box = mailbox_ok(mailbox)
    if kind not in KINDS:
        raise InstallError("kind must be one of %s" % ", ".join(KINDS))
    if not (isinstance(max_minutes, int) and not isinstance(max_minutes, bool)
            and 0 <= max_minutes <= MAX_MINUTES):
        raise InstallError("the time limit must be 0 to %d minutes" % MAX_MINUTES)
    if not isinstance(version, str) or VERSION_RE.fullmatch(version) is None:
        raise InstallError("bad version %r" % (version,))
    lines = template_bytes().decode("ascii").split("\r\n")
    begin, end = lines.index(SETTINGS_BEGIN), lines.index(SETTINGS_END)
    settings = ['  GCHubDir$ = "%s"' % box, "  GCHubMaxS = %d" % (max_minutes * 60),
                '  GCHubKind$ = "%s"' % kind, '  GCHubVer$ = "%s"' % version]
    lines[begin + 1:end] = settings
    at = lines.index(PROTOCOL_LINE)
    lines.insert(at + 1, "! gchub.mac for GC Hub agent %s (%s)" % (version, kind))
    return "\r\n".join(lines).encode("ascii")


# ── finding ChemStation ──────────────────────────────────────────────────
FALLBACK_CORE = "C:\\Chem32\\CORE"
USER_MAC = "user.mac"
MACRO_NAME = "gchub.mac"
PROBE_NAME = "gchub-probe.mac"
BLOCK_BEGIN = "! --- GC Hub (do not edit) ---"
BLOCK_END = "! --- end GC Hub ---"
START_NAME = "gchub-start.mac"
# review B1: CORE_top.mac runs macro "user.mac" with no error trap and loads the views and
# menus after it, so the block loads gchub.mac only when the file is there, under an
# On Error that only prints, and says in one line what it did. The kit's start file
# (start_file) is this block pointed at the probe copy: phase 0 proves it on GC-2.
_BLOCK = (BLOCK_BEGIN,
          "! Starts GC Hub's bridge into ChemStation (gchub.mac) only when its file is there.",
          'On Error Print "GC Hub macro not started - " + _ErrMsg$',
          "If FileStat(MODE, %(test)s) = 1 Then",
          "  Macro %(load)s, go",
          "Else",
          '  Print "GC Hub macro not started - its macro file isn\'t there"',
          "EndIf",
          "On Error",
          BLOCK_END)
BLOCK = tuple(ln % {"test": '_AUTOPATH$ + "%s"' % MACRO_NAME, "load": '"%s"' % MACRO_NAME}
              if "%(" in ln else ln for ln in _BLOCK)


def user_mac_block(nl=b"\r\n"):
    """The GC Hub block for user.mac, with ``nl`` line endings."""
    return nl.join(b.encode("ascii") for b in BLOCK) + nl


def start_file(probe_path):
    """The kit's gchub-start.mac: the user.mac block, line for line, with the
    probe copy's full path in place of CORE's gchub.mac. Loaded with
    ``Macro "<it>"`` (no go), as ChemStation loads user.mac."""
    mailbox_ok(probe_path.rsplit("\\", 1)[0])
    q = '"%s"' % probe_path
    lines = [ln % {"test": q, "load": q} if "%(" in ln else ln for ln in _BLOCK]
    return b"\r\n".join(x.encode("ascii") for x in lines) + b"\r\n"
MAX_USER_MAC = 256 * 1024
OURS = b"! gchub.mac - GC Hub's bridge into ChemStation"
_CP1252_UNDEFINED = {0x81, 0x8D, 0x8F, 0x90, 0x9D}
NO_WRITE = ("the CORE folder %s can't be written by this Windows user: it needs an administrator "
            "(an administrator runs the install, or gives this user write access to the folder)")


def _strip(p):
    return (p or "").strip().rstrip("\\/")


def _key(p):
    return os.path.normcase(os.path.normpath(_strip(p)))


def _core_of(keys):
    """(CORE folder, which key named it) from one [PCS,n] section."""
    import ntpath
    auto = _strip(keys.get("_autopath$"))
    if auto:
        return auto, "_AUTOPATH$"
    prog = (keys.get("program") or "").strip()
    if prog:
        return _strip(ntpath.dirname(prog)), "Program"
    return None, None


def running_image():
    """The running ChemMain.exe's full path, or None (not Windows, not running,
    or not readable). It opens ChemStation's process for a limited query only
    (PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW): no
    message and nothing else is sent. Only asked when no ini names CORE."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Entry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = (wintypes.HANDLE,
                                                                      ctypes.POINTER(Entry))
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                                   wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            return None
        pids = []
        try:
            e = Entry()
            e.dwSize = ctypes.sizeof(Entry)
            ok = k32.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                if e.szExeFile.lower() == "chemmain.exe":
                    pids.append(e.th32ProcessID)
                ok = k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            k32.CloseHandle(snap)
        for pid in pids:
            h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                continue
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return buf.value
            finally:
                k32.CloseHandle(h)
    except (OSError, AttributeError, ValueError):
        return None
    return None


def _plain_text(data):
    """None when ``data`` is plain ANSI text (as ChemStation's macros are),
    else why not."""
    if len(data) > MAX_USER_MAC:
        return "it is larger than %d KB" % (MAX_USER_MAC // 1024)
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data:
        return "it is UTF-16 or holds NUL bytes"
    if data.startswith(b"\xef\xbb\xbf"):
        return "it starts with a UTF-8 byte-order mark"
    bad = [b for b in data if (b < 32 and b not in (9, 10, 13, 26)) or b in _CP1252_UNDEFINED
           or b == 127]
    if bad:
        return "it holds bytes that aren't text (e.g. 0x%02x)" % bad[0]
    return None


class Found:
    """What ``locate`` found, and the one reason it can't install (``problem``)."""

    def __init__(self):
        self.core = None
        self.source = None
        self.rev = None
        self.pcs_path = None
        self.ini_path = None
        self.instruments = []           # [(number, InstName)]
        self.others = []                # [(core, source)] other installs named
        self.user_mac = None
        self.user_mac_exists = False
        self.user_mac_bytes = b""
        self.user_mac_text = None
        self.macro = None
        self.macro_bytes = None
        self.problem = None

    def lines(self):
        out = []
        if self.core is None:
            out.append("ChemStation: not found (%s)." % self.problem)
            return out
        out.append("ChemStation %s, found through %s." % (self.rev or "(revision not given)",
                                                           self.source))
        if self.instruments:
            out.append("Instruments: %s." % ", ".join("%d %s" % (n, name or "(no InstName)")
                                                      for n, name in self.instruments))
        out.append("CORE folder (user.mac and gchub.mac): %s" % self.core)
        if not self.user_mac_exists:
            out.append("user.mac: not there yet (install would create it).")
        else:
            out.append("user.mac: %s (%d bytes):" % (self.user_mac, len(self.user_mac_bytes)))
            if self.user_mac_text is not None:
                for i, ln in enumerate(self.user_mac_text.splitlines(), 1):
                    out.append("  %3d| %s" % (i, ln))
        if self.macro_bytes is not None:
            out.append("gchub.mac is in CORE already (%d bytes)." % len(self.macro_bytes))
        if self.problem:
            out.append("Can't install: %s." % self.problem)
        return out


def _ini_cores(path, label):
    """[(core, source, n, InstName)] and the [PCS] keys of one ini file."""
    from . import probe
    text = probe._read_text(path) if path else None
    if text is None:
        return [], {}
    sections = probe.read_sections(text)
    out = []
    for n, keys in probe._pcs(sections).items():
        core, key = _core_of(keys)
        if core:
            out.append((core, "%s [PCS,%d] %s" % (label, n, key), n,
                        (keys.get("instname") or "").strip() or None))
    return out, sections.get("pcs", {})


def locate(env=None, ini_path=None, win_ini=None, image_fn=None, fallback_core=None):
    """Find ChemStation's CORE folder by itself: ChemStation.ini, then
    win.ini, then the running ChemMain.exe, then C:\\Chem32\\CORE. Reads
    only; ``Found.problem`` is set when it can't install."""
    from . import probe
    f = Found()
    f.ini_path = ini_path or probe.chemstation_ini_path(env)
    cs, pcs = _ini_cores(f.ini_path, "ChemStation.ini")
    wi, _ = _ini_cores(win_ini or probe.win_ini_path(env), "win.ini")
    f.rev = (pcs.get("rev") or "").strip() or None
    f.pcs_path = (pcs.get("path") or "").strip() or None
    named = cs or wi
    if named:
        f.instruments = [(n, name) for _c, _s, n, name in named]
    if not named:
        img = (image_fn or running_image)()
        if img:
            import ntpath
            named = [(_strip(ntpath.dirname(img)), "the running ChemMain.exe (%s)" % img, None,
                      None)]
    if not named:
        fb = FALLBACK_CORE if fallback_core is None else fallback_core
        if os.path.isdir(fb):
            named = [(_strip(fb), "the folder %s" % fb, None, None)]
    if not named:
        f.problem = ("ChemStation wasn't found: no [PCS,n] in ChemStation.ini or win.ini, no "
                     "ChemMain.exe running, and no C:\\Chem32\\CORE folder")
        return f
    core, source = named[0][0], named[0][1]
    if not os.path.isdir(core):
        f.problem = ("%s names %s, but that folder isn't there" % (source, core))
        return f
    seen = {_key(core): (core, source)}
    for c, s, _n, _name in (cs + wi)[1:]:           # every other [PCS,n] either ini names
        if os.path.isdir(c) and _key(c) not in seen:
            seen[_key(c)] = (c, s)
    if len(seen) > 1:
        f.others = list(seen.values())[1:]
        f.problem = ("two ChemStation installs were found (%s); install by hand in the right one"
                     % "; ".join("%s from %s" % (c, s) for c, s in seen.values()))
        return f
    f.core, f.source = core, source
    f.user_mac = os.path.join(core, USER_MAC)
    f.macro = os.path.join(core, MACRO_NAME)
    try:
        with open(f.user_mac, "rb") as fh:
            f.user_mac_bytes = fh.read(MAX_USER_MAC + 1)
        f.user_mac_exists = True
    except FileNotFoundError:
        pass
    except OSError as exc:
        f.problem = "user.mac can't be read (%s)" % exc
        return f
    if f.user_mac_exists:
        why = _plain_text(f.user_mac_bytes)
        if why:
            f.problem = "user.mac isn't plain text (%s); install by hand" % why
            return f
        f.user_mac_text = f.user_mac_bytes.decode("cp1252")
        try:
            _block_span(f.user_mac_text.splitlines())
        except InstallError as exc:
            f.problem = exc.reason
            return f
    try:
        with open(f.macro, "rb") as fh:
            f.macro_bytes = fh.read()
    except OSError:
        f.macro_bytes = None
    if f.macro_bytes is not None and OURS not in f.macro_bytes[:200]:
        f.problem = ("a gchub.mac that isn't GC Hub's is in %s; rename it first, the installer "
                     "won't overwrite it" % core)
        return f
    if not os.access(core, os.W_OK):
        f.problem = NO_WRITE % core
    return f


# ── the user.mac block ───────────────────────────────────────────────────
def _block_span(lines):
    """(first, last) line index of the GC Hub block, or None; InstallError for
    a block that isn't whole."""
    begins = [i for i, ln in enumerate(lines) if ln.strip() == BLOCK_BEGIN]
    ends = [i for i, ln in enumerate(lines) if ln.strip() == BLOCK_END]
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        raise InstallError("user.mac has a GC Hub block that isn't whole (its begin and end lines); "
                           "fix it by hand")
    return begins[0], ends[0]


def _newline(data):
    if b"\r\n" in data:
        return b"\r\n"
    if b"\n" in data:
        return b"\n"
    return b"\r\n"


def _split_keep(data):
    """The file's lines with their own line endings (bytes)."""
    out, start = [], 0
    while start < len(data):
        nl = data.find(b"\n", start)
        end = len(data) if nl < 0 else nl + 1
        out.append(data[start:end])
        start = end
    return out


def _with_block(data):
    """``data`` with the GC Hub block, every other byte unchanged: replaced
    where it is, else after the last line. Returns (new bytes, where)."""
    nl = _newline(data)
    block = user_mac_block(nl)
    lines = _split_keep(data)
    span = _block_span([ln.decode("cp1252").rstrip("\r\n") for ln in lines])
    if span is not None:
        first, last = span
        return b"".join(lines[:first]) + block + b"".join(lines[last + 1:]), (
            "in place of the GC Hub block at lines %d-%d" % (first + 1, last + 1))
    sep = b"" if (not data or data.endswith(b"\n")) else nl
    return data + sep + block, "after line %d" % len(lines)


def _without_block(data):
    lines = _split_keep(data)
    span = _block_span([ln.decode("cp1252").rstrip("\r\n") for ln in lines])
    if span is None:
        return data
    first, last = span
    return b"".join(lines[:first]) + b"".join(lines[last + 1:])


def installed(found):
    """``(the GC Hub block is in user.mac, CORE's gchub.mac is GC Hub's, its
    agent version or None)`` from ``locate()``'s answer."""
    if found is None or found.core is None:
        return False, False, None
    block = False
    if found.user_mac_text is not None:
        try:
            block = _block_span(found.user_mac_text.splitlines()) is not None
        except InstallError:
            block = False
    ours = found.macro_bytes is not None and OURS in found.macro_bytes[:200]
    version = None
    if ours:
        m = re.search(rb"! gchub\.mac for GC Hub agent (\S+) \(", found.macro_bytes[:600])
        version = m.group(1).decode("ascii") if m else None
    return block, ours, version


# ── install, dry run, uninstall ──────────────────────────────────────────
class Result:
    def __init__(self):
        self.lines = []
        self.changed = []
        self.backup = None


def _stamp():
    import time as _t
    return _t.strftime("%Y%m%d-%H%M%S")


def _backup_path(user_mac, stamp):
    base = "%s.gchub-%s" % (user_mac, stamp)
    path, n = base + ".bak", 1
    while os.path.exists(path):
        n += 1
        path = "%s-%d.bak" % (base, n)
    return path


def _can_write(folder):
    """A real write in ``folder`` (a file of our own, removed again): Windows'
    folder permissions aren't what os.access says."""
    probe_path = os.path.join(folder, "gchub-write-check-%d.tmp" % os.getpid())
    try:
        fd = os.open(probe_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        os.remove(probe_path)
        return True
    except OSError:
        return False


def _write(path, data):
    tmp = path + ".gchub-tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


CHANGED = "%s changed since the check: check again; nothing was changed"


def _read_now(path):
    """A file's bytes as they are now (None: not there), read as ``locate`` reads them."""
    try:
        with open(path, "rb") as fh:
            return fh.read(MAX_USER_MAC + 1)
    except FileNotFoundError:
        return None


def _unchanged_since_check(found):
    """The re-review: a person may take minutes over the Yes/No box (the hub's) or
    the dialog (the tray's), and someone may edit user.mac meanwhile. Right
    before anything is written, user.mac and gchub.mac must still be exactly
    what the check saw; else InstallError (nothing written)."""
    seen_user = found.user_mac_bytes if found.user_mac_exists else None
    if _read_now(found.user_mac) != seen_user:
        raise InstallError(CHANGED % "user.mac")
    if _read_now(found.macro) != found.macro_bytes:
        raise InstallError(CHANGED % "gchub.mac")


def _plan(found, mailbox, version):
    if found.problem:
        raise InstallError(found.problem)
    macro = render_macro(mailbox, kind="installed", version=version)
    new_user, where = _with_block(found.user_mac_bytes)
    return macro, new_user, where


def dry_run(found, mailbox, version="dev"):
    """What ``install`` would change, in plain words; changes nothing."""
    try:
        macro, new_user, where = _plan(found, mailbox, version)
    except InstallError as exc:
        return ["Install would be refused: %s." % exc.reason]
    out = []
    if new_user == found.user_mac_bytes and macro == found.macro_bytes:
        return ["GC Hub's macro is already installed in %s: install would change nothing."
                % found.core]
    if new_user != found.user_mac_bytes:
        if found.user_mac_exists:
            out.append("Would back up user.mac to %s" % _backup_path(found.user_mac, "<time>"))
            out.append("Would add these lines to %s, %s (every other byte kept):"
                       % (found.user_mac, where))
        else:
            out.append("Would create %s with these lines:" % found.user_mac)
        out.extend("    " + ln for ln in BLOCK)
    if macro != found.macro_bytes:
        out.append("Would %s %s (%d bytes; its mailbox %s)" % (
            "replace" if found.macro_bytes is not None else "copy gchub.mac to", found.macro,
            len(macro), mailbox_ok(mailbox)))
    out.append("Would create the mailbox folder %s if it isn't there." % mailbox_ok(mailbox))
    out.append("ChemStation loads it at its next start (restart ChemStation).")
    return out


def install(found, mailbox, version="dev", now=None, local_mailbox=None):
    """Install GC Hub's macro: back up user.mac, add the block once (every
    other byte kept), copy gchub.mac into CORE, read both back. Idempotent.
    ``local_mailbox``: the mailbox as this process names it (tests); made
    when missing. InstallError (nothing changed) on any refusal."""
    macro, new_user, where = _plan(found, mailbox, version)
    r = Result()
    user_changes = new_user != found.user_mac_bytes
    macro_changes = macro != found.macro_bytes
    # the mailbox as this process names it: ChemStation's name on the GC PC itself
    box = local_mailbox or (mailbox_ok(mailbox) if os.name == "nt" else None)
    if not user_changes and not macro_changes:
        r.lines.append("GC Hub's macro is already installed in %s: nothing changed." % found.core)
        return r
    if not _can_write(found.core):
        raise InstallError(NO_WRITE % found.core + "; nothing was changed")
    _unchanged_since_check(found)
    if box:
        os.makedirs(box, exist_ok=True)
    if user_changes and found.user_mac_exists:
        r.backup = _backup_path(found.user_mac, (now or _stamp)())
        with open(r.backup, "xb") as fh:
            fh.write(found.user_mac_bytes)
        r.lines.append("Backed up user.mac to %s" % r.backup)
    if macro_changes:
        _write(found.macro, macro)
        r.changed.append(found.macro)
        r.lines.append("Copied gchub.mac into %s (mailbox %s)." % (found.core, mailbox_ok(mailbox)))
    if user_changes:
        _write(found.user_mac, new_user)
        r.changed.append(found.user_mac)
        r.lines.append("Added the GC Hub lines to user.mac, %s; every other line kept as it was."
                       % where)
    with open(found.macro, "rb") as fh:
        ok_macro = fh.read() == macro
    with open(found.user_mac, "rb") as fh:
        ok_user = fh.read() == new_user
    if not (ok_macro and ok_user):
        raise InstallError("%s didn't read back as written; check it by hand (the backup is %s)"
                           % ("gchub.mac" if not ok_macro else "user.mac", r.backup))
    r.lines.append("Both files read back as written.")
    r.lines.append("Next: restart ChemStation; user.mac then starts the GC Hub macro. Its "
                   "heartbeat is the proof (the tray, the hub's Setup page or --status say "
                   "running, about 20 s after ChemStation opens): ChemStation's message line "
                   "ends its start-up on \"Welcome to GC ChemStation.\", never the macro's line.")
    return r


def uninstall(found, now=None):
    """Remove only GC Hub's block from user.mac (after a backup) and its own
    gchub.mac."""
    r = Result()
    if found.core is None or (found.problem and "isn't GC Hub's" not in found.problem
                              and "can't be written" not in found.problem):
        raise InstallError(found.problem or "ChemStation wasn't found")
    new_user = _without_block(found.user_mac_bytes) if found.user_mac_exists else b""
    ours = found.macro_bytes is not None and OURS in found.macro_bytes[:200]
    if new_user == found.user_mac_bytes and not ours:
        r.lines.append("Nothing to remove: no GC Hub block in user.mac and no GC Hub gchub.mac.")
        return r
    if not _can_write(found.core):
        raise InstallError(NO_WRITE % found.core + "; nothing was changed")
    _unchanged_since_check(found)
    if new_user != found.user_mac_bytes:
        r.backup = _backup_path(found.user_mac, (now or _stamp)())
        with open(r.backup, "xb") as fh:
            fh.write(found.user_mac_bytes)
        _write(found.user_mac, new_user)
        r.changed.append(found.user_mac)
        r.lines.append("Backed up user.mac to %s and removed the GC Hub lines from it." % r.backup)
    if ours:
        os.remove(found.macro)
        r.changed.append(found.macro)
        r.lines.append("Removed %s." % found.macro)
    r.lines.append("ChemStation stops loading it at its next start.")
    return r
