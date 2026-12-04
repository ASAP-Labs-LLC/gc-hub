"""v9.1 review, item 8: while ChemStation's log isn't there (GC-1 may never
have one), the bridge looks for the file every poll but reads
ChemStation.ini at most once a minute; a log path the ini names later is
picked up."""
from __future__ import annotations

from gc_agent.chemstation import corelog, logbridge
from gc_agent.ledger import Ledger


def test_the_ini_is_read_at_most_every_60_s(tmp_path, clock, monkeypatch):
    reads = []
    real = corelog.inst_name
    monkeypatch.setattr(corelog, "inst_name", lambda *a, **k: reads.append(1) or real(*a, **k))
    monkeypatch.setattr(corelog, "log_path", lambda *a, **k: str(tmp_path / "missing.TXT"))
    monkeypatch.setattr(corelog, "methods_path", lambda *a, **k: str(tmp_path / "METHODS"))
    lb = logbridge.LogBridge(Ledger(tmp_path / "ledger.db"), lambda: None, {"instrument": 1},
                             clock=clock, ini_path=str(tmp_path / "ChemStation.ini"),
                             running_fn=lambda: None)
    for _ in range(29):
        lb.step()
        clock.advance(2)
    assert len(reads) == 1
    clock.advance(4)
    lb.step()
    assert len(reads) == 2


def test_a_log_path_the_ini_names_later_is_picked_up(tmp_path, clock, monkeypatch):
    ini = tmp_path / "ChemStation.ini"
    log = tmp_path / "TEMP" / "HPCORELOG-ONLINE.TXT"
    # the ini's _INSTPATH$ is a Windows path; here it stands for this temp folder
    monkeypatch.setattr(corelog, "log_path", lambda n=1, ini_path=None, env=None: (
        str(log) if ini.exists() else str(tmp_path / "fallback.TXT")))
    monkeypatch.setattr(corelog, "methods_path", lambda *a, **k: str(tmp_path / "METHODS"))
    lb = logbridge.LogBridge(Ledger(tmp_path / "ledger.db"), lambda: None, {"instrument": 1},
                             clock=clock, ini_path=str(ini), running_fn=lambda: None)
    lb.step()
    assert lb.snapshot()["detail"] == "ChemStation's log isn't there"
    log.parent.mkdir()
    log.write_bytes(b"\xff\xfe" + "Instr 1[2026-12-03 10:42:22.249]: ACQ: AcqSetNewAcqCpStatus: "
                    "PRERUN\r\n".encode("utf-16-le"))
    ini.write_bytes("[PCS,1]\r\nInstName=D7096\r\n".encode("utf-16"))
    clock.advance(30)
    lb.step()
    assert lb.snapshot()["bridge"] == "no-chemstation"          # not before the minute is up
    clock.advance(31)
    lb.step()
    b = lb.snapshot()
    assert (b["bridge"], b["acq_status"], b["inst_name"]) == ("ok", "PRERUN", "D7096")
    assert lb.path == str(log)
