"""The agent suite runs on real GC PCs too (DEPLOY.md "Real-PC check of the
agent"), so it must never touch the real ChemStation: no DDE on a PC where
ChemStation is installed (a DdeConnect broadcasts to every window, and
reading ChemStation over DDE crashed it on GC-2), and only fixture or temp
paths, never C:\\Chem32 or the real ChemStation.ini/win.ini.

GC-2 (2026-12-03, v9.0.1): six ops/executor/runner tests failed there because
the fake ChemStation reported C:\\Chem32\\1\\METHODS, which exists on a GC PC
(without GASOLINE.M), and ops checks the folder on disk."""
from __future__ import annotations

import os
import tempfile

import pytest

import real_pc
from fakes.fake_chemstation import FakeChemStation, FakeRejected
from gc_agent.chemstation import corelog, dde, ops, poller, probe


def _in_temp(path):
    tmp = os.path.realpath(tempfile.gettempdir())
    return os.path.realpath(path).startswith(tmp + os.sep)


def test_the_fakes_folders_are_temp_folders_with_its_methods(clock):
    cs = FakeChemStation(clock)
    for path in (cs.meth_path, cs.data_path, cs.seq_path):
        assert _in_temp(path) and os.path.isdir(path), path
    for m in ("DIESEL.M", "GASOLINE.M"):
        assert os.path.isdir(os.path.join(cs.meth_path, m))
    assert not ops._folder_lacks(cs.meth_path, "GASOLINE.M")


def test_the_cs_fixture_uses_the_tests_own_temp_folder(cs, tmp_path):
    assert os.path.realpath(cs.meth_path).startswith(os.path.realpath(str(tmp_path)))


@pytest.mark.parametrize("path", ["C:\\Chem32\\1\\METHODS", "C:/Chem32/1/DATA", "METHODS",
                                  "/opt/chem32"])
def test_the_fake_refuses_a_real_looking_path(clock, path):
    with pytest.raises(FakeRejected):
        FakeChemStation(clock, meth_path=path)
    cs = FakeChemStation(clock)
    for attr in ("meth_path", "data_path", "seq_path"):
        with pytest.raises(FakeRejected):
            setattr(cs, attr, path)


def test_the_fake_takes_a_temp_path(clock, tmp_path):
    cs = FakeChemStation(clock, data_path=str(tmp_path))
    cs.meth_path = str(tmp_path)
    assert cs.values()["_MethPath$"] == str(tmp_path) and cs.data_path == str(tmp_path)


def test_ini_files_are_never_the_real_windows_ones(tmp_path):
    for path in (probe.win_ini_path(), probe.chemstation_ini_path()):
        assert _in_temp(path), path
    env = {"WINDIR": str(tmp_path)}                    # an explicit env is still honoured
    assert probe.chemstation_ini_path(env) == os.path.join(str(tmp_path), "ChemStation.ini")


@pytest.mark.parametrize("path", ["C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT",
                                  "c:/CHEM32/1/TEMP/HPCORELOG-ONLINE.TXT"])
def test_the_real_log_is_never_opened(path):
    with pytest.raises(AssertionError, match="copies"):
        corelog.open_shared(path)
    assert corelog.log_path(1).lower().startswith("c:\\chem32")    # the default, refused above


@pytest.mark.parametrize("path", ["C:\\Chem32\\1\\METHODS\\", "c:/CHEM32/1/METHODS",
                                  "C:\\Chem32\\1\\METHODS"])
def test_the_real_method_folder_is_never_listed(path):
    """v9.3: the log bridge lists the method folder (spec §26); in a test the
    default (ChemStation.ini's _METHPATH$, else C:\\Chem32\\<n>\\METHODS) is refused."""
    with pytest.raises(AssertionError, match="copies"):
        poller.list_methods(path)
    assert corelog.methods_path(1).lower().startswith("c:\\chem32")   # the default, refused above


def test_a_temp_method_folder_is_still_listed(tmp_path):
    (tmp_path / "DIESEL.M").mkdir()
    assert poller.list_methods(str(tmp_path)) == ["DIESEL.M"]


def test_chemstation_installed(tmp_path):
    ini = tmp_path / "ChemStation.ini"
    assert real_pc.chemstation_installed(chem32=str(tmp_path / "no"), ini=str(ini)) is False
    ini.write_bytes("[PCS]\r\nPath=C:\\Chem32\r\n".encode("utf-16"))
    assert real_pc.chemstation_installed(chem32=str(tmp_path / "no"), ini=str(ini)) is False
    ini.write_bytes("[PCS,1]\r\nInstName=D7096\r\n".encode("utf-16"))
    assert real_pc.chemstation_installed(chem32=str(tmp_path / "no"), ini=str(ini)) is True
    (tmp_path / "Chem32").mkdir()
    assert real_pc.chemstation_installed(chem32=str(tmp_path / "Chem32"),
                                         ini=str(tmp_path / "none.ini")) is True


def test_dde_allowed_only_by_the_variable():
    assert real_pc.dde_allowed({}) is False
    assert real_pc.dde_allowed({"GC_ALLOW_DDE_TESTS": "yes"}) is False
    assert real_pc.dde_allowed({"GC_ALLOW_DDE_TESTS": "1"}) is True


def test_the_dde_guard_refuses_before_user32(monkeypatch):
    real_pc.guard_dde(monkeypatch)
    with pytest.raises(AssertionError, match="GC_ALLOW_DDE_TESTS"):
        dde._load_api()


def test_the_skip_reason_says_why():
    assert "broadcast" in real_pc.DDE_SKIP_REASON and "GC_ALLOW_DDE_TESTS=1" in \
        real_pc.DDE_SKIP_REASON


def test_the_macro_installer_never_finds_or_writes_the_real_chemstation():
    """v9.5: locate() with its defaults finds nothing (the ini files are temp,
    no process query, no C:\\Chem32\\CORE), and a write under C:\\Chem32 fails."""
    from gc_agent.chemstation import macroinstall
    f = macroinstall.locate()
    assert f.core is None and "wasn't found" in f.problem
    assert macroinstall.running_image() is None
    for fn in (lambda: macroinstall._write("C:\\Chem32\\CORE\\user.mac", b"x"),
               lambda: macroinstall._can_write("C:\\Chem32\\CORE")):
        with pytest.raises(AssertionError):
            fn()


def test_the_phase0_kit_never_touches_the_clipboard_or_the_live_mailbox():
    from gc_agent.chemstation import macrolink, macroprobe
    assert macroprobe.set_clipboard("Macro \"x\", go") is False
    assert _in_temp(macrolink.default_mailbox())


def test_an_install_in_a_test_never_makes_the_mailbox_chemstation_names(tmp_path):
    """GC-2's B0: two tests called install() with the fake PC's C:\\Users\\lab\\...
    mailbox, and on a real Windows PC it tried to make that folder (PermissionError).
    Every install in a test makes its mailbox in a temp folder."""
    import os
    import tempfile
    from gc_agent.chemstation import macroinstall as mi
    from test_cs_macroinstall import GC2
    made = []
    real = os.makedirs

    def spy(path, *a, **kw):
        made.append(str(path))
        return real(path, *a, **kw)
    os.makedirs = spy
    try:
        g = GC2(tmp_path)
        real_name = mi.install.__name__
        mi.install(g.locate(), "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent\\cs-mailbox",
                   version="9.5.0")
    finally:
        os.makedirs = real
    assert real_name == "install_in_temp"
    temp = os.path.realpath(tempfile.gettempdir())
    assert all(os.path.realpath(p).startswith(temp) for p in made), made
