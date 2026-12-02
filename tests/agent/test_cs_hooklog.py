"""The optional hook macro (spec §4) and the reader of its log."""
import time
from pathlib import Path

from gc_agent.chemstation.poller import HookLog
from gc_agent.ledger import Ledger

MAC = Path(__file__).resolve().parents[2] / "agent" / "gc_agent" / "chemstation" / "hooks" \
    / "asap_hooks.mac"


def test_the_macro_ships_and_says_what_to_verify():
    text = MAC.read_bytes().decode("ascii")
    for part in ('"PreRun"', '"PostRun"', '"LoadMethod"', '"CloseApp"', "cs_events.log",
                 "VERIFY IN PHASE 0", "_MethFile$", "_DataFile$", "Chr$(9)"):
        assert part in text, part


def _log(tmp_path, clock):
    p = tmp_path / "cs_events.log"
    p.write_bytes(b"2026-12-01 08:00:00\tPreRun\tOLD.M\tOLD01\r\n")
    return p, HookLog(p, Ledger(tmp_path / "ledger.db"), clock=clock)


def test_first_sight_starts_at_the_end(tmp_path, clock):
    p, h = _log(tmp_path, clock)
    assert h.exists() and h.read_new() == []
    with open(str(p), "ab") as fh:
        fh.write(b"2026-12-01 09:00:00\tPreRun\tDIESEL.M\tGC2_R000417\r\n"
                 b"2026-12-01 09:12:00\tPostRun\tDIESEL.M\tGC2_R000417\r\n"
                 b"12/01/2026 09:13:00\tLoadMethod\tGASOLINE.M\t\r\n"
                 b"garbage line\r\n"
                 b"2026-12-01 09:14:00\tSomethingElse\tX\tY\r\n"
                 b"2026-12-01 09:15:00\tClose App\t\t\r\n"
                 b"2026-12-01 09:16:00\tPreRun\tPARTIAL")
    evs = h.read_new()
    h.commit()
    assert [e["kind"] for e in evs] == ["pre-run", "post-run", "method-loaded", "cs-closed"]
    assert evs[0]["at"] == time.mktime(time.strptime("2026-12-01 09:00:00", "%Y-%m-%d %H:%M:%S"))
    assert (evs[0]["method"], evs[0]["data_file"]) == ("DIESEL.M", "GC2_R000417")
    assert evs[2]["data_file"] is None and evs[0]["detail"] == "ChemStation hook"
    assert h.read_new() == []                              # the partial line waits
    with open(str(p), "ab") as fh:
        fh.write(b"\tGC2_R000418\r\n")
    assert [e["data_file"] for e in h.read_new()] == ["GC2_R000418"]


def test_an_uncommitted_read_is_read_again(tmp_path, clock):
    p, h = _log(tmp_path, clock)
    h.read_new()
    with open(str(p), "ab") as fh:
        fh.write(b"2026-12-01 09:00:00\tPreRun\tA.M\tB\r\n")
    assert len(h.read_new()) == 1
    assert len(h.read_new()) == 1
    h.commit()
    assert h.read_new() == []


def test_a_truncated_log_starts_again(tmp_path, clock):
    p, h = _log(tmp_path, clock)
    h.read_new()
    p.write_bytes(b"bad time\tPostRun\tA.M\tB\n")
    evs = h.read_new()
    assert [e["kind"] for e in evs] == ["post-run"] and evs[0]["at"] == clock()


def test_no_log_file(tmp_path, clock):
    h = HookLog(tmp_path / "none.log", Ledger(tmp_path / "l.db"), clock=clock)
    assert not h.exists() and h.read_new() == []
