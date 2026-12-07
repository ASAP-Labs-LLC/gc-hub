"""v9.5 (spec §28): the GC Hub macro's installer finds ChemStation by itself
and installs, checks and uninstalls the macro, on temp folders shaped like
GC-2 (ChemStation B.04.03, a UTF-16 ChemStation.ini, its exact user.mac
with CRLF line endings, whose AsapAIA line is production-critical).

Ryan: "make an installer that does the detecting and installing itself".
It never guesses: no ChemStation, two installs, a user.mac that isn't plain
text, a CORE folder it can't write to, or a GC Hub block it didn't write
whole are refused with the reason, and nothing is changed."""
from __future__ import annotations

import os
import sys

import pytest

from gc_agent.chemstation import macroinstall as mi

GC2_USER_MAC = (
    b"!=====================================================================\r\n"
    b"! user.mac - auto-run at ChemStation startup.\r\n"
    b"! Loads the native AIA/CDF export macro so the D7096 method's\r\n"
    b"! Post-Run Command  \"AsapAIA\"  can write a CDF into each run's .D folder.\r\n"
    b"!=====================================================================\r\n"
    b"Macro \"AsapAIA.mac\"\r\n"
    b"Print \"AsapAIA loaded - set method Post-Run Command/Macro to: AsapAIA\"\r\n")
BLOCK_CRLF = (b"! --- GC Hub (do not edit) ---\r\n"
              b"! Starts GC Hub's bridge into ChemStation (gchub.mac) only when its file is there.\r\n"
              b"On Error Print \"GC Hub macro not started - \" + _ErrMsg$\r\n"
              b"If FileStat(MODE, _AUTOPATH$ + \"gchub.mac\") = 1 Then\r\n"
              b"  Macro \"gchub.mac\", go\r\n"
              b"Else\r\n"
              b"  Print \"GC Hub macro not started - its macro file isn't there\"\r\n"
              b"EndIf\r\n"
              b"On Error\r\n"
              b"! --- end GC Hub ---\r\n")
MAILBOX = "C:\\Users\\user\\AppData\\Local\\ASAPLabs\\gc-agent\\cs-mailbox"


def _ini(chem32, instruments=None, extra=""):
    """GC-2's ChemStation.ini, its folders moved under ``chem32``."""
    core = os.path.join(chem32, "CORE") + os.sep
    inst = os.path.join(chem32, "1") + os.sep
    sections = ["[CHEMSM]", "Lang=ENU", "[PCS,JPN]", "x=1", "[PCS]",
                "Path=%s" % chem32, "Instruments=1", "REV=B.04.03"]
    for n, name, autopath, program in (instruments or [
            (1, "D7096", core, os.path.join(chem32, "CORE", "ChemMain.exe"))]):
        sections += ["[PCS,%d]" % n, "InstName=%s" % name]
        if program:
            sections.append("Program=%s" % program)
        if autopath:
            sections.append("_AUTOPATH$=%s" % autopath)
        sections += ["_EXEPATH$=%s" % core, "_INSTPATH$=%s" % inst,
                     "_DATAPATH$=%sDATA%s" % (inst, os.sep), "_SEQPATH$=%sSEQUENCE%s" % (inst, os.sep),
                     "_METHPATH$=%sMETHODS%s" % (inst, os.sep)]
    text = "\r\n".join(sections) + "\r\n" + extra
    return b"\xff\xfe" + text.encode("utf-16-le")


class GC2:
    def __init__(self, tmp_path, user_mac=GC2_USER_MAC, ini=True):
        self.root = tmp_path
        self.windir = tmp_path / "Windows"
        self.windir.mkdir()
        self.chem32 = str(tmp_path / "Chem32")
        self.core = tmp_path / "Chem32" / "CORE"
        self.core.mkdir(parents=True)
        (self.core / "AsapAIA.mac").write_bytes(b"! AsapAIA\r\n")
        if user_mac is not None:
            (self.core / "user.mac").write_bytes(user_mac)
        if ini:
            (self.windir / "ChemStation.ini").write_bytes(_ini(self.chem32))
        self.env = {"WINDIR": str(self.windir), "LOCALAPPDATA": str(tmp_path / "Local")}
        self.mailbox = tmp_path / "Local" / "ASAPLabs" / "gc-agent" / "cs-mailbox"

    def locate(self, **kw):
        kw.setdefault("image_fn", lambda: None)
        kw.setdefault("fallback_core", str(self.root / "no-C-Chem32" / "CORE"))
        return mi.locate(env=self.env, **kw)

    def snapshot(self):
        out = {}
        for base, _dirs, files in os.walk(str(self.root)):
            for f in files:
                p = os.path.join(base, f)
                out[p] = open(p, "rb").read()
        return out


@pytest.fixture
def gc2(tmp_path):
    return GC2(tmp_path)


# ── finding ChemStation ──────────────────────────────────────────────────
def test_it_finds_gc2_from_chemstation_ini(gc2):
    f = gc2.locate()
    assert f.problem is None
    assert f.core == str(gc2.core) and "ChemStation.ini" in f.source and "_AUTOPATH$" in f.source
    assert f.rev == "B.04.03" and f.instruments == [(1, "D7096")]
    assert f.user_mac == os.path.join(str(gc2.core), "user.mac") and f.user_mac_exists
    assert 'Macro "AsapAIA.mac"' in f.user_mac_text
    words = "\n".join(f.lines())
    for bit in ("B.04.03", "D7096", str(gc2.core), "user.mac", 'Macro "AsapAIA.mac"'):
        assert bit in words


def test_program_names_core_when_autopath_is_missing(gc2):
    (gc2.windir / "ChemStation.ini").write_bytes(_ini(gc2.chem32, [
        (1, "D7096", None, os.path.join(gc2.chem32, "CORE", "ChemMain.exe"))]))
    f = gc2.locate()
    assert f.core == str(gc2.core) and "Program" in f.source


def test_win_ini_when_there_is_no_chemstation_ini(tmp_path):
    g = GC2(tmp_path, ini=False)
    text = ("[windows]\r\nload=\r\n[PCS,1]\r\nInstName=D7096\r\n_AUTOPATH$=%s\r\n"
            % (str(g.core) + os.sep))
    (g.windir / "win.ini").write_bytes(text.encode("cp1252"))
    f = g.locate()
    assert f.core == str(g.core) and "win.ini" in f.source and f.instruments == [(1, "D7096")]


def test_the_running_chemmain_when_no_ini_names_it(tmp_path):
    g = GC2(tmp_path, ini=False)
    f = g.locate(image_fn=lambda: str(g.core / "ChemMain.exe"))
    assert f.core == str(g.core) and "running ChemMain.exe" in f.source


def test_c_chem32_core_last(tmp_path):
    g = GC2(tmp_path, ini=False)
    f = g.locate(fallback_core=str(g.core))
    assert f.core == str(g.core) and f.problem is None


def test_no_chemstation_is_refused_and_nothing_changes(tmp_path):
    g = GC2(tmp_path, ini=False)
    (g.core / "user.mac").unlink()
    before = g.snapshot()
    f = g.locate()
    assert f.core is None and "wasn't found" in f.problem
    with pytest.raises(mi.InstallError) as e:
        mi.install(f, MAILBOX, version="9.5.0")
    assert "wasn't found" in e.value.reason
    assert g.snapshot() == before


def test_two_installs_are_refused(gc2, tmp_path):
    other = tmp_path / "D" / "Chem32"
    (other / "CORE").mkdir(parents=True)
    (gc2.windir / "ChemStation.ini").write_bytes(_ini(gc2.chem32, [
        (1, "D7096", str(gc2.core) + os.sep, None),
        (2, "GC1", str(other / "CORE") + os.sep, None)]))
    before = gc2.snapshot()
    f = gc2.locate()
    assert "two ChemStation installs" in f.problem
    assert str(gc2.core) in f.problem and str(other / "CORE") in f.problem
    with pytest.raises(mi.InstallError):
        mi.install(f, MAILBOX, version="9.5.0")
    assert gc2.snapshot() == before


def test_win_ini_naming_another_core_is_two_installs(gc2, tmp_path):
    other = tmp_path / "Old" / "CORE"
    other.mkdir(parents=True)
    (gc2.windir / "win.ini").write_bytes(("[PCS,1]\r\n_AUTOPATH$=%s\r\n" % other).encode())
    assert "two ChemStation installs" in gc2.locate().problem


def test_a_core_folder_that_isnt_there(gc2, tmp_path):
    (gc2.windir / "ChemStation.ini").write_bytes(_ini(str(tmp_path / "Gone")))
    f = gc2.locate()
    assert f.core is None and "isn't there" in f.problem


# ── installing ───────────────────────────────────────────────────────────
def test_install_on_gc2_keeps_every_byte_and_adds_the_block_after(gc2):
    f = gc2.locate()
    r = mi.install(f, MAILBOX, version="9.5.0", now=lambda: "20261205-140000")
    new = (gc2.core / "user.mac").read_bytes()
    assert new == GC2_USER_MAC + BLOCK_CRLF
    assert new.startswith(GC2_USER_MAC)                  # AsapAIA's lines byte for byte, first
    backup = gc2.core / "user.mac.gchub-20261205-140000.bak"
    assert backup.read_bytes() == GC2_USER_MAC
    mac = (gc2.core / "gchub.mac").read_bytes()
    assert mac == mi.render_macro(MAILBOX, version="9.5.0")
    assert ('GCHubDir$ = "%s"' % MAILBOX).encode() in mac
    assert r.changed and r.backup == str(backup)
    words = "\n".join(r.lines)
    assert "Backed up user.mac" in words and "restart ChemStation" in words
    assert "read back" in words


def test_install_twice_changes_nothing_the_second_time(gc2):
    mi.install(gc2.locate(), MAILBOX, version="9.5.0", now=lambda: "20261205-140000")
    before = gc2.snapshot()
    r = mi.install(gc2.locate(), MAILBOX, version="9.5.0", now=lambda: "20261205-150000")
    assert not r.changed and "already installed" in "\n".join(r.lines)
    assert gc2.snapshot() == before


def test_a_newer_version_replaces_only_the_macro(gc2):
    mi.install(gc2.locate(), MAILBOX, version="9.5.0", now=lambda: "20261205-140000")
    r = mi.install(gc2.locate(), MAILBOX, version="9.5.1", now=lambda: "20261205-150000")
    assert (gc2.core / "user.mac").read_bytes() == GC2_USER_MAC + BLOCK_CRLF
    assert b'"9.5.1"' in (gc2.core / "gchub.mac").read_bytes()
    assert r.backup is None                              # user.mac didn't change: no new backup


@pytest.mark.parametrize("orig,block_nl", [
    (b"Macro \"AsapAIA.mac\"\nPrint \"x\"\n", b"\n"),
    (b"Macro \"AsapAIA.mac\"\r\nPrint \"x\"", b"\r\n"),          # no newline at its end
    (b"", b"\r\n"),
    (b"Macro \"A.mac\"\r\nPrint \"\xe9t\xe9\"\r\n", b"\r\n")])     # ANSI (cp1252) text
def test_line_endings_and_encoding_as_found(tmp_path, orig, block_nl):
    g = GC2(tmp_path, user_mac=orig)
    mi.install(g.locate(), MAILBOX, version="9.5.0", now=lambda: "20261205-140000")
    new = (g.core / "user.mac").read_bytes()
    assert new.startswith(orig)
    sep = b"" if (not orig or orig.endswith(b"\n")) else block_nl
    assert new == orig + sep + BLOCK_CRLF.replace(b"\r\n", block_nl)


def test_no_user_mac_gets_one_with_only_the_block(tmp_path):
    g = GC2(tmp_path, user_mac=None)
    f = g.locate()
    assert not f.user_mac_exists
    r = mi.install(f, MAILBOX, version="9.5.0")
    assert (g.core / "user.mac").read_bytes() == BLOCK_CRLF and r.backup is None


@pytest.mark.parametrize("bad", [
    "\ufeffMacro \"x.mac\"\r\n".encode("utf-16"), b"Macro \"x\"\x00\r\n",
    b"\xef\xbb\xbfMacro \"x.mac\"\r\n", b"\x81\x8d binary"])
def test_a_user_mac_that_isnt_plain_text_is_refused(tmp_path, bad):
    g = GC2(tmp_path, user_mac=bad)
    before = g.snapshot()
    f = g.locate()
    assert "isn't plain text" in f.problem
    with pytest.raises(mi.InstallError):
        mi.install(f, MAILBOX, version="9.5.0")
    assert g.snapshot() == before


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="POSIX permissions (Windows: the install's write check is the test)")
def test_a_core_folder_it_cant_write_is_refused(gc2):
    before = gc2.snapshot()
    os.chmod(str(gc2.core), 0o555)
    try:
        f = gc2.locate()
        assert "can't be written" in f.problem and "needs an administrator" in f.problem
        with pytest.raises(mi.InstallError):
            mi.install(f, MAILBOX, version="9.5.0")
    finally:
        os.chmod(str(gc2.core), 0o755)
    assert gc2.snapshot() == before


def test_the_write_check_refuses_before_anything_changes(gc2, monkeypatch):
    before = gc2.snapshot()
    monkeypatch.setattr(mi, "_can_write", lambda folder: False)
    with pytest.raises(mi.InstallError) as e:
        mi.install(gc2.locate(), MAILBOX, version="9.5.0")
    assert "can't be written" in e.value.reason and "needs an administrator" in e.value.reason
    assert "ChemStation runs as" not in e.value.reason
    assert gc2.snapshot() == before


def test_a_half_block_is_never_guessed_at(tmp_path):
    g = GC2(tmp_path, user_mac=GC2_USER_MAC + b"! --- GC Hub (do not edit) ---\r\nMacro \"x\"\r\n")
    f = g.locate()
    assert "GC Hub" in f.problem and "by hand" in f.problem


def test_an_old_block_is_replaced_where_it_is(tmp_path):
    old = (GC2_USER_MAC + b"! --- GC Hub (do not edit) ---\r\nMacro \"gchub.mac\"\r\nGCHubStart\r\n"
           b"! --- end GC Hub ---\r\nPrint \"after\"\r\n")
    g = GC2(tmp_path, user_mac=old)
    mi.install(g.locate(), MAILBOX, version="9.5.0")
    assert (g.core / "user.mac").read_bytes() == GC2_USER_MAC + BLOCK_CRLF + b"Print \"after\"\r\n"


def test_someone_elses_gchub_mac_is_never_overwritten(gc2):
    (gc2.core / "gchub.mac").write_bytes(b"! a lab macro\r\n")
    f = gc2.locate()
    assert "gchub.mac" in f.problem and "isn't GC Hub's" in f.problem


def test_a_backup_is_never_overwritten(gc2):
    (gc2.core / "user.mac.gchub-20261205-140000.bak").write_bytes(b"earlier")
    r = mi.install(gc2.locate(), MAILBOX, version="9.5.0", now=lambda: "20261205-140000")
    assert (gc2.core / "user.mac.gchub-20261205-140000.bak").read_bytes() == b"earlier"
    assert r.backup.endswith("user.mac.gchub-20261205-140000-2.bak")


# ── the dry run ──────────────────────────────────────────────────────────
def test_the_dry_run_says_exactly_what_install_would_change_and_changes_nothing(gc2):
    before = gc2.snapshot()
    lines = mi.dry_run(gc2.locate(), MAILBOX, version="9.5.0")
    assert gc2.snapshot() == before
    words = "\n".join(lines)
    assert "Would back up" in words and "user.mac" in words
    assert 'Macro "gchub.mac", go' in words and "after line 7" in words
    assert 'If FileStat(MODE, _AUTOPATH$ + "gchub.mac") = 1 Then' in words
    assert "gchub.mac" in words and str(gc2.core) in words
    mi.install(gc2.locate(), MAILBOX, version="9.5.0")
    assert "already installed" in "\n".join(mi.dry_run(gc2.locate(), MAILBOX, version="9.5.0"))


def test_the_dry_run_of_a_refusal_says_why(tmp_path):
    g = GC2(tmp_path, ini=False)
    assert "wasn't found" in "\n".join(mi.dry_run(g.locate(), MAILBOX, version="9.5.0"))


# ── uninstalling ─────────────────────────────────────────────────────────
def test_uninstall_removes_only_the_block_and_its_macro(gc2):
    mi.install(gc2.locate(), MAILBOX, version="9.5.0", now=lambda: "20261205-140000")
    r = mi.uninstall(gc2.locate(), now=lambda: "20261205-150000")
    assert (gc2.core / "user.mac").read_bytes() == GC2_USER_MAC
    assert not (gc2.core / "gchub.mac").exists()
    assert (gc2.core / "AsapAIA.mac").exists()
    assert (gc2.core / "user.mac.gchub-20261205-150000.bak").read_bytes() == GC2_USER_MAC + BLOCK_CRLF
    assert r.changed
    r = mi.uninstall(gc2.locate(), now=lambda: "20261205-160000")
    assert not r.changed and "nothing to remove" in "\n".join(r.lines).lower()


def test_uninstall_keeps_lines_after_the_block(tmp_path):
    g = GC2(tmp_path, user_mac=GC2_USER_MAC + BLOCK_CRLF + b"Print \"after\"\r\n")
    mi.uninstall(g.locate())
    assert (g.core / "user.mac").read_bytes() == GC2_USER_MAC + b"Print \"after\"\r\n"


def test_install_makes_the_mailbox_folder(gc2):
    mi.install(gc2.locate(), MAILBOX, version="9.5.0", local_mailbox=str(gc2.mailbox))
    assert gc2.mailbox.is_dir()


# ── the re-review: an install never loses an edit made while the person decided ─
EDIT = b"Macro \"lab-extra.mac\", go\r\n"


def test_install_refuses_when_user_mac_changed_since_the_check(gc2):
    """The hub's Yes/No box and the tray's dialog stay up while a person decides:
    a line added to user.mac meanwhile is never written over (and nothing else
    changes: no backup, no gchub.mac)."""
    found = gc2.locate()
    with open(found.user_mac, "ab") as fh:
        fh.write(EDIT)
    before = gc2.snapshot()
    with pytest.raises(mi.InstallError) as e:
        mi.install(found, MAILBOX, version="9.5.0")
    assert e.value.reason == "user.mac changed since the check: check again; nothing was changed"
    assert gc2.snapshot() == before
    assert (gc2.core / "user.mac").read_bytes() == GC2_USER_MAC + EDIT


def test_install_refuses_a_user_mac_made_since_the_check(tmp_path):
    g = GC2(tmp_path, user_mac=None)
    found = g.locate()
    (g.core / "user.mac").write_bytes(EDIT)
    with pytest.raises(mi.InstallError) as e:
        mi.install(found, MAILBOX, version="9.5.0")
    assert "user.mac changed since the check" in e.value.reason
    assert (g.core / "user.mac").read_bytes() == EDIT


def test_uninstall_refuses_when_user_mac_changed_since_the_check(gc2):
    mi.install(gc2.locate(), MAILBOX, version="9.5.0")
    found = gc2.locate()
    with open(found.user_mac, "ab") as fh:
        fh.write(EDIT)
    installed = (gc2.core / "user.mac").read_bytes()
    with pytest.raises(mi.InstallError) as e:
        mi.uninstall(found)
    assert e.value.reason == "user.mac changed since the check: check again; nothing was changed"
    assert (gc2.core / "user.mac").read_bytes() == installed and (gc2.core / "gchub.mac").exists()


def test_an_unchanged_user_mac_installs_as_before(gc2):
    r = mi.install(gc2.locate(), MAILBOX, version="9.5.0")
    assert r.changed and (gc2.core / "user.mac").read_bytes().startswith(GC2_USER_MAC)


# the re-review's mutant N3: the gchub.mac half of the re-read before writing
OTHER_MAC = b"! someone else's gchub.mac\r\nName Other\r\nEndMacro\r\n"


def _backups(core):
    return sorted(n for n in os.listdir(str(core)) if n.lower().startswith("user.mac.gchub-"))


@pytest.mark.parametrize("older", [False, True])
def test_install_refuses_when_gchub_mac_changed_since_the_check(gc2, older):
    """gchub.mac put in CORE (or an older GC Hub one changed) between the check
    and the install: refused, nothing written, no backup."""
    if older:
        (gc2.core / "gchub.mac").write_bytes(
            mi.render_macro(MAILBOX, kind="installed", version="9.4.9"))
    found = gc2.locate()
    (gc2.core / "gchub.mac").write_bytes(OTHER_MAC)
    snap = gc2.snapshot()
    with pytest.raises(mi.InstallError) as e:
        mi.install(found, MAILBOX, version="9.5.0")
    assert e.value.reason == "gchub.mac changed since the check: check again; nothing was changed"
    assert gc2.snapshot() == snap and _backups(gc2.core) == []
    assert (gc2.core / "gchub.mac").read_bytes() == OTHER_MAC
    assert (gc2.core / "user.mac").read_bytes() == GC2_USER_MAC


def test_uninstall_refuses_when_gchub_mac_changed_since_the_check(gc2):
    mi.install(gc2.locate(), MAILBOX, version="9.5.0")
    found = gc2.locate()
    (gc2.core / "gchub.mac").write_bytes(OTHER_MAC)
    snap = gc2.snapshot()
    with pytest.raises(mi.InstallError) as e:
        mi.uninstall(found)
    assert "gchub.mac changed since the check" in e.value.reason
    assert gc2.snapshot() == snap
