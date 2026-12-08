"""v9.5.2's review (32cb3c6), the agent's side: each probe as a test.

MUST 1: a table over 200 rows (cb.MAX_ROWS) was emptied with a copy of only 200.
MUST 2: an agent restart dropped a queued abort.
SHOULD 4: the table is read again right before DelTabRow. SHOULD 5: the abort's wait
follows the run (it ended: at once; a new injection: from it). SHOULD 6: a restart
during empty or put-back is reported, with the copy's name. SHOULD 7: put-back fixes
what a write left (fix_left) and takes the newest copy emptied and not yet back."""
from __future__ import annotations

import glob
import json
import os
from datetime import datetime

from gc_agent.chemstation import cmdbuild as cb
from gc_agent.chemstation import labtable, phase0
from gc_agent.chemstation.seqrunner import SeqRunner
from seqkit import BLANK, QC, TableKit, go
from test_cs_phase0 import Kit


def _copies(kit):
    return sorted(glob.glob(os.path.join(phase0.backup_dir(kit.cl), labtable.PREFIX + "*.json")))


def _rows(n):
    return [{"Vial": 1 + i % 100, "SampleName": "S%03d" % i, "Method": "SIMDISTB"} for i in range(n)]


# ── MUST 1 ──────────────────────────────────────────────────────────────────
def test_a_table_over_200_rows_is_never_emptied(tmp_path, hub, clock):
    kit = Kit(tmp_path, hub, clock)
    kit.cs.table = _rows(cb.MAX_ROWS + 10)
    kit.cl.ask_total_s = 100000.0
    out = kit.req("empty-table", inst_name="D7096", count=cb.MAX_ROWS + 10,
                  first=["S000", "S001", "S002"])
    assert out == "refused" and "at the PC" in kit.final()["error"]
    assert len(kit.cs.table) == cb.MAX_ROWS + 10 and _copies(kit) == []


def test_a_copy_shorter_than_the_table_never_empties_it(tmp_path, hub, clock, monkeypatch):
    kit = Kit(tmp_path, hub, clock)
    real = labtable.seqtable.read
    monkeypatch.setattr(labtable.seqtable, "read", lambda cl, n, **kw: real(cl, n, **kw)[:-1])
    assert kit.req("empty-table", inst_name="D7096", count=2, first=["Blank", "42100"]) != "done"
    assert len(kit.cs.table) == 2


def test_phase_0_never_keeps_a_lab_table_over_200_rows(tmp_path, hub, clock):
    kit = Kit(tmp_path, hub, clock)
    kit.cs.table = _rows(cb.MAX_ROWS + 1)
    kit.cl.ask_total_s = 100000.0
    assert kit.req("write-test-table", qc_name="AF26", method="SIMDISTB.M") != "done"
    assert len(kit.cs.table) == cb.MAX_ROWS + 1 and phase0.backup_path(kit.cl) is None


# ── SHOULD 4 ────────────────────────────────────────────────────────────────
def test_a_table_that_changes_while_it_is_copied_is_left_and_the_copy_kept(tmp_path, hub, clock,
                                                                          monkeypatch):
    kit = Kit(tmp_path, hub, clock)
    real = phase0._write_json

    def wj(path, k):
        real(path, k)
        if len(kit.cs.table) == 2:
            kit.cs.table.append({"Vial": 9, "SampleName": "late", "Method": "SIMDISTB"})
    monkeypatch.setattr(phase0, "_write_json", wj)
    assert kit.req("empty-table", inst_name="D7096", count=2, first=["Blank", "42100"]) == "refused"
    assert "changed" in kit.final()["error"] and len(kit.cs.table) == 3
    assert len(_copies(kit)) == 1


def test_a_window_opened_during_the_copy_stops_the_delete(tmp_path, hub, clock, monkeypatch):
    kit = Kit(tmp_path, hub, clock)
    before = [dict(r) for r in kit.cs.table]
    real = phase0._write_json
    hit = []

    def wj(path, k):
        real(path, k)
        if not hit:
            hit.append(1)
            kit.pc.windows.open("Sequence Table: D7096")
    monkeypatch.setattr(phase0, "_write_json", wj)
    assert kit.req("empty-table", inst_name="D7096", count=2, first=["Blank", "42100"]) == "refused"
    assert kit.cs.table == before


# ── SHOULD 6 ────────────────────────────────────────────────────────────────
def test_a_restart_while_emptying_is_reported_with_the_copy(tmp_path, hub, clock, monkeypatch):
    kit = Kit(tmp_path, hub, clock)
    real = phase0._write_json

    def crash(path, k):
        real(path, k)
        raise SystemExit("the PC lost power")           # after the copy, before DelTabRow
    monkeypatch.setattr(phase0, "_write_json", crash)
    try:
        kit.req("empty-table", inst_name="D7096", count=2, first=["Blank", "42100"])
    except SystemExit:
        pass
    monkeypatch.setattr(phase0, "_write_json", real)
    p0 = phase0.Phase0(kit.cl, kit.outbox, client_fn=lambda: kit.client, consent_fn=lambda: True,
                       block_fn=lambda: {}, busy_fn=lambda: False, inst_name_fn=lambda: "D7096",
                       clock=clock)
    p0.step(kit.rules.state)
    kit.deliver()
    f = kit.final()
    assert f["state"] == "failed" and "restarted" in f["error"]
    assert f["result"]["kept"] == os.path.basename(_copies(kit)[0])


# ── SHOULD 7 ────────────────────────────────────────────────────────────────
def test_put_back_takes_the_newest_copy_emptied_and_not_yet_back(tmp_path, hub, clock):
    kit = Kit(tmp_path, hub, clock)
    kit.req("empty-table", rid="csr_1", inst_name="D7096", count=2, first=["Blank", "42100"])
    kit.req("put-table-back", rid="csr_2", inst_name="D7096")
    kit.cs.table = [dict(kit.cs.table[0], Vial=5, SampleName="26-1")]
    kit.req("empty-table", rid="csr_3", inst_name="D7096", count=1, first=["26-1"])
    # a copy written but never emptied (its table changed): never the one put back
    path = labtable._new_path(kit.cl)
    phase0._write_json(path, {"saved_at": "x", "columns": {}, "rows": [], "kind": "emptied",
                              "emptied_at": None})
    assert kit.req("put-table-back", rid="csr_4", inst_name="D7096") == "done"
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1"]


def test_put_back_uses_fix_left():
    import inspect
    assert "fix_left" in inspect.getsource(labtable.put_back)


# ── MUST 2, SHOULD 5: the abort's wait ──────────────────────────────────────
def _inj(kit):
    return datetime.fromisoformat(kit.runner.t["last_inj"]).timestamp()


def _abort(kit):
    return kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {}, "issued_by": "Ryan"})


def _ended(kit, rid="csr_1"):
    return [b["state"] for r, b in kit.hub.cs_control_reports
            if r == rid and b["state"] in ("done", "failed", "refused")]


def test_a_queued_abort_survives_an_agent_restart(tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    inj = _inj(kit)
    assert _abort(kit) == "queued"
    r = kit.runner
    kit.runner = SeqRunner(r.outbox, r.ledger, r.client_fn, r.cmd, r.consent_fn, r.block_fn,
                           r.inst_name_fn, clock=clock)
    kit.runner.set_sequence(7)
    while clock() < inj + 200 and not kit.typed("StopMethod"):
        kit.step(dt=1.0)
    assert kit.typed("StopMethod") and inj + 59 <= clock() < inj + 70
    assert kit.run_until(lambda: _ended(kit), dt=5.0)
    assert _ended(kit)[-1] == "done"


def test_a_run_that_ends_during_the_wait_stops_at_once(tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    kit.cs.RUN_S, kit.cs.NOTREADY_S = 400.0, 30.0
    kit.runner.abort_wait_s = 580.0
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    assert _abort(kit) == "queued"
    assert kit.run_until(lambda: kit.typed("StopMethod"), dt=1.0, limit=2000)
    assert len(kit.cs.injections) == 1                       # never into the next injection


# ── the re-review of b9162fb ────────────────────────────────────────────────
def test_a_copy_being_emptied_when_the_agent_stopped_goes_back(tmp_path, hub, clock, monkeypatch):
    """Item 6: DelTabRow ran, the agent stopped before it wrote that the table was
    emptied: the copy is marked "being emptied" first, so it can still go back."""
    kit = Kit(tmp_path, hub, clock)
    real = phase0._write_json

    def wj(path, k):
        if k.get("emptied_at"):                       # the last write: after DelTabRow
            raise SystemExit("the PC lost power")
        real(path, k)
    monkeypatch.setattr(phase0, "_write_json", wj)
    try:
        kit.req("empty-table", inst_name="D7096", count=2, first=["Blank", "42100"])
    except SystemExit:
        pass
    monkeypatch.setattr(phase0, "_write_json", real)
    assert kit.cs.table == []
    k = json.load(open(_copies(kit)[0], encoding="utf-8"))
    assert k.get("emptying_at") and not k.get("emptied_at")
    assert kit.req("put-table-back", rid="csr_2", inst_name="D7096") == "done"
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "42100"]


def test_e4_a_copy_that_doesnt_read_back_exactly_never_empties(tmp_path, hub, clock, monkeypatch):
    """Survivor E4: the copy's numbers are checked against ChemStation's own."""
    kit = Kit(tmp_path, hub, clock)
    real = labtable.seqtable.read

    def read(cl, n, **kw):
        rows = real(cl, n, **kw)
        if "Vial" in rows[0]:
            rows[0] = dict(rows[0], Vial="3")             # a number the copy got wrong
        return rows
    monkeypatch.setattr(labtable.seqtable, "read", read)
    assert kit.req("empty-table", inst_name="D7096", count=2, first=["Blank", "42100"]) != "done"
    assert len(kit.cs.table) == 2


def test_a4_a_sequence_that_ends_during_the_wait_ends_the_abort(tmp_path, hub, clock):
    """Survivor A4: ChemStation's sequence ended while an abort waited for the autosampler:
    the request ends, said so (nothing more runs), never left open."""
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    assert _abort(kit) == "queued"
    kit.cs.log("ACQ", "Get _SEQUENCEON==0")             # the sequence ends, the log still in RUN
    kit.runner.step(kit.rules.state, kit.rules.feed(kit.tail.poll(), t=clock()))
    if kit.outbox.pending():
        kit.outbox.deliver(kit.client)
    got = [b for r, b in kit.hub.cs_control_reports if r == "csr_1" and b["state"] == "done"]
    assert got and "nothing more runs" in got[-1]["detail"]
    assert kit.typed("StopMethod") == []


def test_a5_the_agent_takes_only_a_wait_from_20_to_600_s():
    """Survivor A5: the hub's abort_wait_s checked again on the agent."""
    from types import SimpleNamespace
    from gc_agent.chemstation import logbridge
    for given, want in ((30, 30.0), (600, 600.0), (19, 60.0), (601, 60.0), (True, 60.0),
                        ("30", 60.0), (None, 60.0)):
        lb = SimpleNamespace(runner=SimpleNamespace(), phase0=SimpleNamespace())
        logbridge.LogBridge._apply_abort_wait(lb, {"abort_wait_s": given})
        assert (lb.runner.abort_wait_s, lb.phase0.abort_wait_s) == (want, want), given


def test_r13_put_back_sets_again_what_a_write_left(tmp_path, hub, clock, monkeypatch):
    """Survivor R13: a put-back whose first compare fails over cells the write left is
    fixed (seqtable.fix_left), never failed outright."""
    kit = Kit(tmp_path, hub, clock)
    kit.req("empty-table", rid="csr_1", inst_name="D7096", count=2, first=["Blank", "42100"])
    real_put, real_check = labtable.seqtable.put_rows, phase0._check_put_back
    calls = {"check": 0, "fix": 0}

    def put_rows(cl, rows, cells, columns, **kw):
        real_put(cl, rows, cells, columns, **kw)
        return {(1, "SampleName")}                         # a cell it left as it was

    def check(cl, k):
        calls["check"] += 1
        if calls["check"] == 1:
            raise labtable.seqtable.Mismatch("row 1 SampleName differs")
        return real_check(cl, k)

    def fix_left(cl, rows, columns, left, inst, send, recheck):
        calls["fix"] += 1
        recheck()
    monkeypatch.setattr(labtable.seqtable, "put_rows", put_rows)
    monkeypatch.setattr(phase0, "_check_put_back", check)
    monkeypatch.setattr(labtable.seqtable, "fix_left", fix_left)
    assert kit.req("put-table-back", rid="csr_2", inst_name="D7096") == "done"
    assert calls == {"check": 2, "fix": 1}
