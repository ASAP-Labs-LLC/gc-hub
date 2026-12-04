"""v9.1 (coordinator, GC-2): many of GC-2's closes are crashes Windows
recorded (WER ``AppCrash_ChemMain.exe_*`` folders in
``%ProgramData%\\Microsoft\\Windows\\WER\\ReportArchive`` and ``ReportQueue``,
at the same minutes). When ChemMain.exe disappears the live agent lists those
two folders (the listing only: nothing in them is opened) for a report newer
than the last time it saw ChemStation running, and says "ChemStation
crashed". A replay has no process list and no WER: its wording stays."""
from __future__ import annotations

import builtins
import os
from datetime import datetime

import pytest

from gc_agent.chemstation import corelog, logbridge, logrules
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


@pytest.fixture
def wer(tmp_path):
    roots = [tmp_path / "WER" / "ReportArchive", tmp_path / "WER" / "ReportQueue"]
    for r in roots:
        r.mkdir(parents=True)

    def report(root, name, mtime):
        d = roots[root] / name
        d.mkdir()
        (d / "Report.wer").write_text("x", encoding="utf-8")
        os.utime(str(d), (mtime, mtime))
        return d
    return [str(r) for r in roots], report


def test_wer_roots_from_programdata():
    got = corelog.wer_roots({"ProgramData": "D:\\PD"})
    assert got == ["D:\\PD\\Microsoft\\Windows\\WER\\ReportArchive",
                   "D:\\PD\\Microsoft\\Windows\\WER\\ReportQueue"]
    assert corelog.wer_roots({})[0].startswith("C:\\ProgramData\\")


def test_a_new_chemmain_crash_report(wer):
    roots, report = wer
    assert corelog.chemstation_crashed(1000.0, roots=roots) is False
    report(1, "AppCrash_ChemMain.exe_83ec8b55_1d2c3_cab_0123", 1005.0)
    assert corelog.chemstation_crashed(1000.0, roots=roots) is True
    assert corelog.chemstation_crashed(1006.0, roots=roots) is False        # older than "since"


def test_only_chemmain_s_reports_count(wer):
    roots, report = wer
    report(0, "AppCrash_explorer.exe_1_2", 2000.0)
    report(0, "AppHang_ChemMain.exe_1_2", 2000.0)
    assert corelog.chemstation_crashed(1000.0, roots=roots) is False
    report(0, "appcrash_chemmain.EXE_1_2", 2000.0)
    assert corelog.chemstation_crashed(1000.0, roots=roots) is True


def test_no_wer_folder_is_not_known(tmp_path):
    assert corelog.chemstation_crashed(0.0, roots=[str(tmp_path / "none")]) is None


def test_the_reports_are_never_opened(wer, monkeypatch):
    roots, report = wer
    report(0, "AppCrash_ChemMain.exe_1_2", 2000.0)

    def no_open(*a, **k):
        raise AssertionError("a WER file was opened")
    monkeypatch.setattr(builtins, "open", no_open)
    monkeypatch.setattr(os, "open", no_open)
    assert corelog.chemstation_crashed(1000.0, roots=roots) is True


def test_the_suite_never_lists_the_real_wer_folder():
    assert all("no-real-windows" in r for r in corelog.wer_roots())


# ── the rules: crashed, closed, closed unexpectedly ───────────────────────

def test_a_crash_says_so():
    r = logrules.Rules()
    r.process(True, T("2026-12-03 10:40:00.000"))
    [e] = r.process(False, T("2026-12-03 10:41:30.000"), crashed=True)
    assert (e["kind"], e["detail"]) == ("cs-closed", "ChemStation crashed")


def test_with_a_process_list_the_log_s_close_waits_for_it():
    """GC-2 crashed during closes (WM_TOP_BYE ... end of PHOENIX at a WER
    report's minute): the process check decides the words."""
    r = logrules.Rules()
    r.process(True, T("2026-10-26 10:47:00.000"))
    ev = r.feed([L("2026-10-26 10:47:15.151", "TOP: in WM_TOP_BYE"),
                 L("2026-10-26 10:47:46.471", "TOP: end of PHOENIX Toplevel")])
    assert ev == []
    [e] = r.process(False, T("2026-10-26 10:47:50.000"), crashed=True)
    assert e["detail"] == "ChemStation crashed"


def test_with_a_process_list_a_normal_close_is_still_closed():
    r = logrules.Rules()
    r.process(True, T("2026-10-26 10:47:00.000"))
    r.feed([L("2026-10-26 10:47:15.151", "TOP: in WM_TOP_BYE"),
            L("2026-10-26 10:47:46.471", "TOP: end of PHOENIX Toplevel")])
    [e] = r.process(False, T("2026-10-26 10:47:50.000"), crashed=False)
    assert e["detail"] == "ChemStation was closed"


def test_a_replay_keeps_its_words():
    r = logrules.Rules()
    ev = r.feed([L("2026-10-26 10:47:15.151", "TOP: in WM_TOP_BYE"),
                 L("2026-10-26 10:47:46.471", "TOP: end of PHOENIX Toplevel")])
    assert [e["detail"] for e in ev] == ["ChemStation was closed"]


# ── the live bridge looks in WER when ChemMain.exe is gone ────────────────

class Proc:
    def __init__(self):
        self.running = True

    def __call__(self):
        return self.running


def _bridge(tmp_path, hub, clock, roots):
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes(b"\xff\xfe" + "Instr 1[2026-12-03 10:42:22.249]: ACQ: AcqSetNewAcqCpStatus: "
                    "PRERUN\r\n".encode("utf-16-le"))
    proc = Proc()
    client = HubClient(hub.url, hub.token, version="9.1.0")
    ini = tmp_path / "ChemStation.ini"           # v9.3: a temp method folder, never C:\Chem32
    ini.write_bytes(("[PCS,1]\r\n_METHPATH$=%s\r\n" % (tmp_path / "METHODS")).encode("utf-16"))
    lb = logbridge.LogBridge(Ledger(tmp_path / "ledger.db"), lambda: client,
                             {"instrument": 1, "log_enabled": True}, clock=clock, path=str(log),
                             ini_path=str(ini), running_fn=proc, wer_roots=roots)
    return lb, proc


@pytest.mark.parametrize("report_at,words", [(-10, "ChemStation crashed"),
                                             (-3600, "ChemStation closed unexpectedly"),
                                             (None, "ChemStation closed unexpectedly")])
def test_the_bridge_says_crashed_when_windows_saw_a_crash(tmp_path, hub, clock, wer, report_at,
                                                         words):
    roots, report = wer
    lb, proc = _bridge(tmp_path, hub, clock, roots)
    lb.step()                                         # seen running at clock()
    clock.advance(30)
    proc.running = False
    if report_at is not None:
        report(1, "AppCrash_ChemMain.exe_x_y", clock() + report_at)
    lb.step()
    assert [(e["kind"], e["detail"]) for e in hub.cs_events] == [("cs-closed", words)]
