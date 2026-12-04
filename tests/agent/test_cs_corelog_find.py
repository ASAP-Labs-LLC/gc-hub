"""v9.1 (spec §24 "The file", "ChemStation running"): where the log is
(ChemStation.ini's _INSTPATH$, else C:\\Chem32\\<n>\\), ChemStation's own
name for the GC (InstName), and whether ChemMain.exe is in the process list
(no handle to the process, nothing sent to it)."""
from __future__ import annotations

import os
import sys

import pytest

from gc_agent.chemstation import corelog

# GC-2's C:\Windows\ChemStation.ini, cut down (UTF-16 LE with a BOM on GC-2)
INI = ("[PCS]\r\nPath=C:\\Chem32\r\nInstruments=1\r\nREV=B.04.03\r\n\r\n"
       "[PCS,1]\r\nInstType=68GC\r\nInstName=D7096\r\nProgram=C:\\Chem32\\CORE\\ChemMain.exe\r\n"
       "_DDEOnLine=hpcore23360\r\n_EXEPATH$=C:\\Chem32\\CORE\\\r\n_INSTPATH$=C:\\Chem32\\1\\\r\n"
       "[PCS,2]\r\nInstName=GC 1 Front\r\n_INSTPATH$=D:\\Chem32\\2\r\n")


@pytest.fixture
def ini(tmp_path):
    def make(text=INI, encoding="utf-16"):
        p = tmp_path / "ChemStation.ini"
        p.write_bytes(text.encode(encoding))
        return str(p)
    return make


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8", "utf-8-sig", "cp1252", "utf-16-le"])
def test_the_log_path_and_name_from_chemstation_ini(ini, encoding):
    path = ini(encoding=encoding)
    assert corelog.log_path(1, ini_path=path) == "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"
    assert corelog.log_path(2, ini_path=path) == "D:\\Chem32\\2\\TEMP\\HPCORELOG-ONLINE.TXT"
    assert corelog.inst_name(1, ini_path=path) == "D7096"
    assert corelog.inst_name(2, ini_path=path) == "GC 1 Front"


def test_the_fallback_when_the_ini_says_nothing(ini, tmp_path):
    missing = str(tmp_path / "nope.ini")
    assert corelog.log_path(1, ini_path=missing) == "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"
    assert corelog.log_path(3, ini_path=ini()) == "C:\\Chem32\\3\\TEMP\\HPCORELOG-ONLINE.TXT"
    assert corelog.inst_name(3, ini_path=ini()) is None
    assert corelog.inst_name(1, ini_path=missing) is None
    odd = ini("[PCS,1]\r\n_INSTPATH$=\r\nInstName=  \r\n")
    assert corelog.log_path(1, ini_path=odd) == "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"
    assert corelog.inst_name(1, ini_path=odd) is None


def test_the_default_ini_is_windows_own(tmp_path):
    windir = tmp_path / "Windows"
    windir.mkdir()
    (windir / "ChemStation.ini").write_bytes(INI.encode("utf-16"))
    env = {"WINDIR": str(windir)}
    assert corelog.log_path(1, env=env) == "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"
    assert corelog.inst_name(1, env=env) == "D7096"


def test_chemstation_running_from_the_process_names():
    assert corelog.chemstation_running(names=lambda: {"explorer.exe", "chemmain.exe"}) is True
    assert corelog.chemstation_running(names=lambda: {"explorer.exe"}) is False
    assert corelog.chemstation_running(names=lambda: None) is None

    def broken():
        raise OSError("no")
    assert corelog.chemstation_running(names=broken) is None


@pytest.mark.skipif(sys.platform == "win32", reason="elsewhere only")
def test_off_windows_the_process_list_is_not_known():
    assert corelog.process_names() is None
    assert corelog.chemstation_running() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process list")
def test_the_windows_process_list_names_this_python():
    names = corelog.process_names()
    assert names and os.path.basename(sys.executable).lower() in names
    assert corelog.chemstation_running(names=lambda: names) is ("chemmain.exe" in names)


def test_the_process_list_opens_no_process():
    """Spec §24: no handle to ChemStation's process, nothing sent to it."""
    import inspect
    src = inspect.getsource(corelog)
    for word in ("OpenProcess", "TerminateProcess", "PostMessage", "SendMessage", "Dde"):
        assert word not in src, word
