"""v9.4 (spec §27, Ryan 2026-12-04: the four steps run FROM THE HUB): the
phase-0 steps arrive as allowlisted control requests (``read-table``,
``write-test-table``, ``run-test``, ``abort-test``; fields only, never
command text) and the agent runs them with the CLI's refusals: the tray's
Allow remote control on, the box found, an idle GC per the log to write or
run, the test table running to pause; no hub sequence on this GC. The
outcome goes back on the request's report in plain words, the table read
back as ``result.rows``."""
from __future__ import annotations

from datetime import datetime

import pytest

from fakes import fake_cmdline as fk
from gc_agent.chemstation import cmdline, corelog, logrules, phase0
from gc_agent.chemstation.outbox import Outbox
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger


class Kit:
    def __init__(self, tmp_path, hub, clock):
        self.hub, self.clock = hub, clock
        self.consent = True
        self.busy = False
        log = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.cs = fk.FakeCmdChemStation(clock, log_path=log, rows=[
            {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
            {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB"}],
            answers=(fk.CS_ANSWERS, str(tmp_path / "a")))
        self.win = fk.FakeWin32(self.cs)
        self.cl = cmdline.CmdLine(self.win, answers_dir=str(tmp_path / "a"), clock=clock,
                                  sleep=clock.advance, consent_fn=lambda: self.consent,
                                  cs_answers_dir=fk.CS_ANSWERS)
        self.outbox = Outbox(Ledger(tmp_path / "ledger.db"), clock=clock)
        self.client = HubClient(hub.url, hub.token, timeout=5)
        self.tail = corelog.LogTail(str(log))
        self.rules = logrules.Rules()
        self.rules.warm(self.tail.start(), now=datetime.fromtimestamp(clock()), t=clock())
        self.p0 = phase0.Phase0(self.cl, self.outbox, client_fn=lambda: self.client,
                                consent_fn=lambda: self.consent, block_fn=lambda: {},
                                busy_fn=lambda: self.busy, inst_name_fn=lambda: "D7096",
                                clock=clock)

    def req(self, op, rid="csr_1", **args):
        if op in ("write-test-table", "run-test", "abort-test",
                  "restore-table") and "inst_name" not in args and args.get("qc_name") != 'A"F':
            args["inst_name"] = "D7096"            # the hub sends the GC's ChemStation name
        out = self.p0.handle({"id": rid, "op": op, "args": args, "issued_by": "Ryan"},
                             self.rules.state)
        self.deliver()
        return out

    def step(self, n=1, dt=2.0):
        for _ in range(n):
            self.clock.advance(dt)
            self.cs.tick()
            self.rules.feed(self.tail.poll(), t=self.clock())
            self.p0.step(self.rules.state)
            self.deliver()

    def deliver(self):
        if self.outbox.pending():
            self.outbox.deliver(self.client)

    def final(self, rid="csr_1"):
        bodies = [b for r, b in self.hub.cs_control_reports if r == rid and b["state"] != "accepted"]
        return bodies[-1] if bodies else None


@pytest.fixture
def kit(tmp_path, hub, clock):
    return Kit(tmp_path, hub, clock)


def test_read_table_reports_the_rows(kit):
    assert kit.req("read-table") == "done"
    f = kit.final()
    assert f["state"] == "done" and "2 rows" in f["detail"]
    rows = f["result"]["rows"]
    assert [(r["Vial"], r["SampleName"]) for r in rows] == [("1", "Blank"), ("7", "42100")]
    assert f["result"]["acq_status"] == "PRERUN" and f["result"]["inst_name"] == "D7096"
    assert all(t.startswith(("Open ", "Print #", "Close #")) for t in kit.cs.typed)


def test_a_column_chemstation_lacks_is_named(kit):
    del kit.cs.columns["DataFile"]
    kit.req("read-table")
    f = kit.final()
    assert f["state"] == "done" and f["result"]["missing_columns"] == ["DataFilename or DataFile"]
    assert "DataFile" in f["detail"]


def test_write_test_table(kit):
    assert kit.req("write-test-table", qc_name="AF26", method="SIMDISTB.M") == "done"
    f = kit.final()
    assert f["state"] == "done" and "Nothing was run" in f["detail"]
    assert [(r["Vial"], r["SampleName"]) for r in kit.cs.table] == [(1, "Blank"), (2, "AF26")]
    files = [r["DataFile"] for r in kit.cs.table]
    assert files[0].startswith("GCHUB_") and files[0].endswith("_1") and files[1].endswith("_2")
    assert [r["SampleName"] for r in f["result"]["rows"]] == ["Blank", "AF26"]
    assert "RunSequence" not in kit.cs.typed


def _done(kit, rid):
    f = kit.final(rid)
    return f is not None and f["state"] in ("done", "failed", "refused")


def test_step_3_runs_the_test_block_and_sees_it_stop_by_itself(kit):
    """Review fix 9: what production relies on: ChemStation runs the block and
    stops by itself after its last row (vial 2, the QC sample)."""
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("run-test", rid="csr_2", qc_name="AF26") == "sent"
    kit.step(3)                                 # (round 3: new data-file names settle first)
    assert "RunSequence" in kit.cs.typed
    for _ in range(1000):
        kit.step(dt=5.0)
        if _done(kit, "csr_2"):
            break
    f = kit.final("csr_2")
    assert f["state"] == "done", f
    assert "stopped by itself" in f["detail"] and kit.cs.seq_on == 0
    assert [v for _r, v, _f in kit.cs.injections] == [1, 2]
    assert not any(t in ("StopMethod", "PauseSequence") for t in kit.cs.typed)


def test_step_4_starts_it_again_and_aborts_during_the_blank(kit):
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"
    for _ in range(1000):
        kit.step(dt=5.0)
        if _done(kit, "csr_3"):
            break
    f = kit.final("csr_3")
    assert f["state"] == "done", f
    assert "during the blank" in f["detail"] and "lab's table is back" in f["detail"]
    assert [v for _r, v, _f in kit.cs.injections] == [1]        # vial 2 never ran
    typed = [t for t in kit.cs.typed if t in ("RunSequence", "StopMethod")]
    assert typed == ["RunSequence", "StopMethod"]
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "42100"]   # the lab's, back


def test_step_4_aborts_only_once_the_blank_is_injected(kit):
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    kit.req("abort-test", rid="csr_3", qc_name="AF26")
    for _ in range(10):
        if "RunSequence" in kit.cs.typed:
            break
        kit.step(dt=1.0)
    kit.step(dt=1.0)
    assert "StopMethod" not in kit.cs.typed and kit.cs.phase == "prerun"


@pytest.mark.parametrize("op, args", [("read-table", {}),
                                      ("write-test-table", {"qc_name": "AF26",
                                                            "method": "SIMDISTB.M"}),
                                      ("run-test", {"qc_name": "AF26"}),
                                      ("abort-test", {"qc_name": "AF26"})])
def test_every_step_needs_consent_at_the_pc(kit, op, args):
    kit.consent = False
    assert kit.req(op, **args) == "refused"
    assert "Allow remote control" in kit.final()["error"]
    assert kit.cs.typed == []


def test_no_box_refuses(kit):
    kit.win.windows.pop(fk.TOP)
    assert kit.req("read-table") == "refused"
    assert "isn't open" in kit.final()["error"]


def test_writing_and_running_need_an_idle_gc(kit):
    kit.cs.run_sequence()
    kit.step()
    assert kit.req("write-test-table", qc_name="AF26", method="SIMDISTB.M") == "refused"
    assert "not idle" in kit.final()["error"]
    assert not any(t.startswith("DelTabRow") for t in kit.cs.typed)


def test_run_test_needs_the_test_table(kit):
    assert kit.req("run-test", qc_name="AF26") == "refused"
    assert "test table" in kit.final()["error"]
    assert "RunSequence" not in kit.cs.typed


def test_step_4_needs_the_test_table_and_an_idle_gc(kit):
    assert kit.req("abort-test", rid="csr_1", qc_name="AF26") == "refused"
    assert "test table" in kit.final("csr_1")["error"]
    kit.cs.run_sequence()                          # the lab's own sequence
    kit.step()
    assert kit.req("abort-test", rid="csr_2", qc_name="AF26") == "refused"
    assert not any(t in ("RunSequence", "StopMethod") for t in kit.cs.typed)


def test_never_while_the_hubs_sequence_runs(kit):
    kit.busy = True
    for op, args in (("read-table", {}),                  # review fix 8: not even a read
                     ("write-test-table", {"qc_name": "AF26", "method": "SIMDISTB.M"}),
                     ("run-test", {"qc_name": "AF26"}), ("abort-test", {"qc_name": "AF26"})):
        assert kit.req(op, **args) == "refused"
    assert kit.cs.typed == []


@pytest.mark.parametrize("op, args", [("write-test-table", {"qc_name": 'A"F', "method": "X.M"}),
                                      ("write-test-table", {"qc_name": "AF26"}),
                                      ("write-test-table", {"qc_name": "AF26", "method": "X;Y.M"}),
                                      ("read-table", {"x": 1}),
                                      ("run-test", {}), ("format-c", {})])
def test_bad_requests_type_nothing(kit, op, args):
    assert kit.req(op, **args) in ("refused", "ignored")
    assert kit.cs.typed == []


def test_the_hub_not_confirming_runs_nothing(kit):
    kit.hub.cs_control_script["csr_1"] = [(409, {"error": "expired"})]
    assert kit.req("read-table") == "not-accepted"
    assert kit.cs.typed == []


# ── round 3, A3: step 1 reads only on an idle GC (it types many readback commands) ──
def test_reading_the_table_needs_an_idle_gc(kit):
    kit.cs.run_sequence()                              # the lab's own sequence
    kit.step()
    assert kit.req("read-table") == "refused"
    assert "not idle" in kit.final()["error"]
    assert kit.cs.typed == []


def test_reading_the_table_on_an_unknown_state_is_refused(kit):
    st = corelog.LogState()                            # the log said nothing yet
    out = kit.p0.handle({"id": "csr_9", "op": "read-table", "args": {}, "issued_by": "Ryan"}, st)
    kit.deliver()
    assert out == "refused" and "not idle" in kit.final("csr_9")["error"]
    assert kit.cs.typed == []


# ── round 3, B1: step 3 says whether an edit-collision line followed RunSequence ──
def _run_step_3(kit):
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("run-test", rid="csr_2", qc_name="AF26") == "sent"
    for _ in range(1000):
        kit.step(dt=5.0)
        if _done(kit, "csr_2"):
            break
    return kit.final("csr_2")


@pytest.mark.parametrize("logged", [True, False])
def test_step_3_says_whether_a_collision_line_followed_runsequence(kit, logged):
    kit.cs.start_collision = logged
    f = _run_step_3(kit)
    assert f["state"] == "done", f
    assert f["result"]["edit_collision_at_start"] is logged
    words = "logged an edit-collision line as it started"
    assert (words in f["detail"]) is logged
    if not logged:
        assert "no edit-collision line" in f["detail"]


# ── round 3, B5: a step the agent held when it stopped is reported when it starts ──
def _restart(kit):
    kit.p0 = phase0.Phase0(kit.cl, kit.outbox, client_fn=lambda: kit.client,
                           consent_fn=lambda: kit.consent, block_fn=lambda: {},
                           busy_fn=lambda: kit.busy, inst_name_fn=lambda: "D7096",
                           clock=kit.clock)


def test_a_step_held_when_the_agent_stopped_is_reported_as_unknown(kit):
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("run-test", rid="csr_2", qc_name="AF26") == "sent"
    kit.step(3)
    assert kit.final("csr_2") is None                       # still running
    _restart(kit)                                           # the agent restarts mid-step
    assert kit.p0.busy() is False
    kit.step()
    f = kit.final("csr_2")
    assert f["state"] == "failed" and f["error"].startswith("unknown: the agent restarted")
    kit.step(5)
    assert len([b for r, b in kit.hub.cs_control_reports if r == "csr_2"
                and b["state"] != "accepted"]) == 1         # said once


def test_a_finished_step_is_not_reported_again_after_a_restart(kit):
    assert kit.req("read-table", rid="csr_1") == "done"
    _restart(kit)
    kit.step(2)
    assert len([b for r, b in kit.hub.cs_control_reports if r == "csr_1"
                and b["state"] != "accepted"]) == 1


# ── round 3, B8: every trial run gets its own data-file names; the log's are compared ──
def _run(kit, op, rid):
    assert kit.req(op, rid=rid, qc_name="AF26") == "sent"
    for _ in range(1000):
        kit.step(dt=5.0)
        if _done(kit, rid):
            break
    return kit.final(rid)


def test_step_4_never_reuses_step_3s_data_file_names(kit):
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert _run(kit, "run-test", "csr_2")["state"] == "done"
    kit.step(30)
    assert _run(kit, "abort-test", "csr_3")["state"] == "done"
    names = [f for _r, _v, f in kit.cs.injections]
    assert len(names) == 3 and len(set(names)) == 3              # step 3's two, step 4's blank
    assert all(n.startswith("GCHUB_") for n in names)


def test_the_log_naming_the_tables_data_files_is_said(kit):
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    f = _run(kit, "run-test", "csr_2")
    assert f["state"] == "done" and f["result"]["data_file_mismatch"] is False
    assert "named the data files the table gave" in f["detail"]
    assert f["result"]["data_files"]["log"] == [n + ".D" for n in f["result"]["data_files"]["table"]]


def test_a_data_file_chemstation_did_not_use_is_reported(kit):
    kit.cs.honor_data_file = False                 # RunSequence ignores DataFilename
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    f = _run(kit, "run-test", "csr_2")
    assert f["state"] == "done" and f["result"]["data_file_mismatch"] is True
    assert "didn't use the table's data-file names" in f["detail"] and "049F4901" in f["detail"]
