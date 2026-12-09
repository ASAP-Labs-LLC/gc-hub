"""v9.4 (spec §27; coordinator, 2026-12-04): the agent finds the sequence
table's real column names before it writes (read-only, row 0: GC-2's header
lists DataFilename and InjVial, not DataFile and Inj), and the trial never
loses the lab's table: before the 2-line test table is written, the current
table is read back in full and kept in the agent's folder; after the
trial's last step (stop), and on request (``restore-table``, the CLI's
``--restore-table``), it is written back and read back to compare. Nothing
ever saves a sequence file (no save command is in the allowlist), so the
lab's DEF_GC1.S on disk is never touched."""
from __future__ import annotations

import io
import json
import os

import pytest

from fakes import fake_cmdline as fk
from test_cs_phase0 import Kit
from gc_agent.chemstation import cmdbuild as cb
from gc_agent.chemstation import macroprobe, phase0, seqtable

LAB = [{"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "Dilution": 1.0},
       {"Vial": 2, "SampleName": "AF26", "Method": "SIMDISTB", "SampleInfo": "AF26, lot 7"},
       {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB", "Amount": 2.5}]


@pytest.fixture
def gc2(tmp_path, hub, clock):
    k = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "gc2.log", rows=LAB,
                               columns=fk.GC2_COLUMNS, numeric=fk.GC2_NUM)
    k.cs = k.pc.cs = k.pc.mac.cs = cs                    # the macro runs on GC-2's columns
    from gc_agent.chemstation import corelog, logrules
    from datetime import datetime
    k.tail = corelog.LogTail(str(tmp_path / "gc2.log"))
    k.rules = logrules.Rules()
    k.rules.warm(k.tail.start(), now=datetime.fromtimestamp(clock()), t=clock())
    return k


def _lab_rows(cs):
    return [(r["Vial"], r["SampleName"], r["Method"], r["Dilution"], r["Amount"], r["SampleInfo"])
            for r in cs.table]


# ── the column names, found read-only ───────────────────────────────────────
def test_discover_finds_gc2s_names_by_enumeration(gc2):
    cols = seqtable.discover(gc2.cl)
    assert cols["DataFilename"] == 0 and cols["InjVial"] == 1      # TabColType codes
    assert "DataFile" not in cols and "Inj" not in cols and "Comment" not in cols
    assert cols["Dilution"] == 1 and cols["SampleInfo"] == 0
    assert all(t.startswith(("Open ", "Print #", "Close #")) for t in gc2.cs.typed)


def test_the_hubs_table_goes_into_the_names_found(gc2):
    run = {"id": 5, "vial": 3, "name": "26-1183", "kind": "sample", "method": "SIMDISTB.M",
           "data_file": "GC2_R000005", "instrument_name": "D7096"}
    seqtable.write_and_check(gc2.cl, [run])
    assert gc2.cs.table[0]["DataFilename"] == "GC2_R000005" and gc2.cs.table[0]["InjVial"] == 1
    writes = [t for t in gc2.cs.typed if t.startswith("SetTab")]
    assert not any('"Comment"' in t or '"DataFile"' in t for t in writes)


def test_no_data_file_column_writes_nothing(gc2):
    del gc2.cs.columns["DataFilename"]
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.write_and_check(gc2.cl, [{"id": 5, "vial": 3, "name": "x", "kind": "sample",
                                           "method": "A.M", "data_file": "A",
                                           "instrument_name": "D7096"}])
    assert "data file" in exc.value.reason
    assert not any(t.startswith(("DelTabRow", "InsTabRow", "SetTab")) for t in gc2.cs.typed)


# ── the lab's table is kept, then put back ──────────────────────────────────
def _backup(k):
    return json.loads(open(phase0.backup_path(k.cl), encoding="utf-8").read())


def test_writing_the_test_table_keeps_the_labs_table_first(gc2):
    assert gc2.req("write-test-table", qc_name="AF26", method="SIMDISTB.M") == "done"
    saved = _backup(gc2)
    assert [r["SampleName"] for r in saved["rows"]] == ["Blank", "AF26", "42100"]
    assert saved["rows"][2]["Amount"] in ("2.500000", "2.5")
    assert saved["rows"][1]["SampleInfo"] == "AF26, lot 7"
    assert [r["SampleName"] for r in gc2.cs.table] == ["Blank", "AF26"]
    assert "kept" in gc2.final()["detail"]


def test_a_second_write_is_refused_until_the_labs_table_is_back(gc2):
    """Review fix 2: a kept table that wasn't put back is never overwritten."""
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert gc2.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M") == \
        "refused"
    assert "Put the lab's table back" in gc2.final("csr_2")["error"]
    assert [r["SampleName"] for r in _backup(gc2)["rows"]] == ["Blank", "AF26", "42100"]
    assert gc2.req("restore-table", rid="csr_3") == "done"
    gc2.clock.advance(2)
    assert gc2.req("write-test-table", rid="csr_4", qc_name="AF26", method="SIMDISTB.M") == "done"
    kept = sorted(os.listdir(os.path.dirname(phase0.backup_path(gc2.cl))))
    assert len(kept) == 2 and all(n.startswith("lab-table-") for n in kept)    # timestamped, kept


def test_an_interrupted_write_then_a_retry_keeps_the_labs_table(gc2):
    """The reviewer's scenario: ChemStation stops taking commands half-way
    through writing the test table; trying step 2 again must not keep the
    half-written table as "the lab's"."""
    cs = gc2.cs
    gc2.cl.pickup_s = 3
    n = {"set": 0}

    def hook(text):
        if text.startswith("SetTabText") or text.startswith("SetTabVal"):
            n["set"] += 1
            if n["set"] == 2:
                gc2.pc.freeze()         # ChemStation stops taking commands mid-write
    cs.on_command = hook
    with pytest.raises(Exception):
        phase0.write_test(gc2.cl, "AF26", "SIMDISTB.M", "D7096")
    cs.on_command = None
    gc2.pc.freeze(False)
    gc2.pc.advance(3)                   # the macro beats again once ChemStation is free
    with pytest.raises(phase0.Refusal):
        phase0.write_test(gc2.cl, "AF26", "SIMDISTB.M", "D7096")
    kept = json.load(open(phase0.backup_path(gc2.cl)))
    assert [(r.get("Vial"), r.get("SampleName")) for r in kept["rows"]] == [
        ("1", "Blank"), ("2", "AF26"), ("7", "42100")]
    assert phase0.restore(gc2.cl, "D7096") == 3
    assert [r["SampleName"] for r in cs.table] == ["Blank", "AF26", "42100"]


def test_the_trials_last_step_puts_the_labs_table_back(gc2):
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.req("abort-test", rid="csr_3", qc_name="AF26")
    for _ in range(500):
        gc2.step(dt=5.0)
        f = gc2.final("csr_3")
        if f is not None:
            break
    assert f["state"] == "done" and "lab's table is back" in f["detail"]
    assert f["result"]["restored"] is True
    assert _lab_rows(gc2.cs) == before


def test_restore_on_request(gc2):
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert gc2.req("restore-table", rid="csr_2") == "done"
    assert _lab_rows(gc2.cs) == before
    assert "read back" in gc2.final("csr_2")["detail"]


def test_restore_needs_a_kept_table_and_an_idle_gc(gc2):
    assert gc2.req("restore-table", rid="csr_1") == "refused"
    assert "no kept table" in gc2.final("csr_1")["error"]
    gc2.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.run_sequence()
    gc2.step()
    assert gc2.req("restore-table", rid="csr_3") == "refused"
    assert "not idle" in gc2.final("csr_3")["error"]


def test_a_value_that_cant_be_put_back_stops_the_write(gc2):
    gc2.cs.table[1]["SampleInfo"] = 'say "hi"; Macro x'
    assert gc2.req("write-test-table", qc_name="AF26", method="SIMDISTB.M") == "failed"
    assert "couldn't put back" in gc2.final()["error"]
    assert [r["SampleName"] for r in gc2.cs.table] == ["Blank", "AF26", "42100"]
    assert phase0.backup_path(gc2.cl) is None


def test_the_cli_restores(gc2, clock):
    gc2.req("write-test-table", qc_name="AF26", method="SIMDISTB.M")
    out = io.StringIO()
    kw = dict(link_for=lambda c, m: gc2.cl, log_path=str(gc2.tail.path), clock=clock,
              sleep=gc2.pc.advance, mailbox=str(gc2.pc.box), record=str(gc2.pc.agent / "r.txt"))
    code = macroprobe.main(["--restore-table"], out=out, **kw)
    assert code == 2 and "--i-am-at-the-pc" in out.getvalue()
    out = io.StringIO()
    code = macroprobe.main(["--restore-table", "--i-am-at-the-pc"], out=out, **kw)
    assert code == 0, out.getvalue()
    assert "back" in out.getvalue()
    assert [r["SampleName"] for r in gc2.cs.table] == ["Blank", "AF26", "42100"]


def test_nothing_saves_a_sequence_file():
    for text in ("SaveSequence", 'SaveSequence _SeqPath$, "DEF_GC1.S"', "SaveSeq", "SaveMethod",
                 "SaveSequenceAs", 'Macro "x.mac", go'):
        assert not cb.allowed(text)
    assert not [n for n in dir(cb) if "save" in n.lower()]


# ── round 3, B7: the lab's table goes back on every safe way out, and only over the test table ──
def _steps_until(k, rid, n=800, dt=5.0):
    for _ in range(n):
        k.step(dt=dt)
        f = k.final(rid)
        if f is not None:
            return f
    return k.final(rid)


def _restart(k):
    k.p0 = phase0.Phase0(k.cl, k.outbox, client_fn=lambda: k.client,
                         consent_fn=lambda: k.consent, block_fn=lambda: {},
                         busy_fn=lambda: k.busy, inst_name_fn=lambda: "D7096", clock=k.clock)


def test_restore_refuses_when_chemstation_no_longer_holds_the_test_table(gc2):
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.table = [dict(gc2.cs.columns, Vial=9, SampleName="someone's")] * 3   # loaded at the PC
    assert gc2.req("restore-table", rid="csr_2") == "refused"
    assert "has changed since the test table was written" in gc2.final("csr_2")["error"]
    assert [r["SampleName"] for r in gc2.cs.table] == ["someone's"] * 3


def test_restore_puts_table_back_when_chemstation_is_empty(gc2):
    """v10.2.1: emptying ChemStation's table (0 rows) never soft-locks restore."""
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.table = []
    assert gc2.req("restore-table", rid="csr_2") == "done"
    assert _lab_rows(gc2.cs) == before


def test_restore_succeeds_if_chemstation_already_holds_kept_table(gc2):
    """v10.2.1: if ChemStation closed and reopened with the lab's original table,
    restore recognizes it and unblocks Step 2 without rewriting."""
    orig = [dict(r) for r in gc2.cs.table]
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.table = orig
    assert gc2.req("restore-table", rid="csr_2") == "done"
    assert gc2.req("write-test-table", rid="csr_3", qc_name="AF26", method="SIMDISTB.M") == "done"


def test_clear_kept_table_unblocks_soft_lock_without_overwriting(gc2):
    """v10.2.1: Reset kept table marks the stale backup dismissed, leaves
    ChemStation's current table untouched, and lets Step 2 run again."""
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.table = [dict(gc2.cs.columns, Vial=9, SampleName="other_seq")] * 3
    assert gc2.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M") == "refused"
    assert gc2.req("clear-kept-table", rid="csr_3") == "done"
    assert [r["SampleName"] for r in gc2.cs.table] == ["other_seq"] * 3
    assert gc2.req("write-test-table", rid="csr_4", qc_name="AF26", method="SIMDISTB.M") == "done"


def test_restore_refuses_a_copy_already_put_back(gc2):
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert gc2.req("restore-table", rid="csr_2") == "done"
    gc2.cs.table[0]["SampleName"] = "edited since"            # someone's work since then
    assert gc2.req("restore-table", rid="csr_3") == "refused"
    assert "already put back" in gc2.final("csr_3")["error"]
    assert gc2.cs.table[0]["SampleName"] == "edited since"


def test_a_failed_start_puts_the_labs_table_back(gc2):
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.run_sequence = lambda: None                        # ChemStation never starts it
    gc2.req("run-test", rid="csr_2", qc_name="AF26")
    f = _steps_until(gc2, "csr_2")
    assert f["state"] == "failed" and "did not start" in f["error"]
    gc2.step(3)
    assert _lab_rows(gc2.cs) == before


def test_a_timeout_puts_it_back_once_idle(gc2, monkeypatch):
    monkeypatch.setattr(phase0, "BLOCK_WAIT_S", 600)
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.RUN_S = 10 ** 6                                    # the blank's run goes on and on
    gc2.req("run-test", rid="csr_2", qc_name="AF26")
    f = _steps_until(gc2, "csr_2")
    assert f["state"] == "failed" and "still on" in f["error"]
    gc2.step(20)
    assert _lab_rows(gc2.cs) != before                        # not while it runs
    gc2.cs.stop_method()                                      # someone stops it at the PC
    gc2.step(3)
    assert _lab_rows(gc2.cs) == before


def test_consent_turned_off_puts_it_back_when_consent_returns(gc2):
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.req("abort-test", rid="csr_3", qc_name="AF26")
    for _ in range(200):
        gc2.step(dt=1.0)
        if gc2.cs.phase == "prerun" and gc2.cs.row == 0:
            break
    gc2.consent = False                                       # turned off at the PC
    f = _steps_until(gc2, "csr_3")
    assert f["state"] == "failed"
    assert _steps_until(gc2, "never", n=600) is None and gc2.cs.seq_on == 0
    assert _lab_rows(gc2.cs) != before                        # can't type: consent is off
    gc2.consent = True
    gc2.step(3)
    assert _lab_rows(gc2.cs) == before


def test_an_agent_restart_puts_it_back_when_idle(gc2):
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    _restart(gc2)
    gc2.step(3)
    assert _lab_rows(gc2.cs) == before


def test_an_agent_restart_never_writes_over_someones_sequence(gc2):
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cs.table = [dict(gc2.cs.columns, Vial=9, SampleName="someone's")] * 3
    _restart(gc2)
    gc2.step(3)
    assert [r["SampleName"] for r in gc2.cs.table] == ["someone's"] * 3


def test_step_3_done_keeps_the_test_table_for_step_4(gc2):
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.req("run-test", rid="csr_2", qc_name="AF26")
    assert _steps_until(gc2, "csr_2")["state"] == "done"
    gc2.step(10)
    assert phase0.is_test_table(gc2.cl, "AF26")


def test_a_start_that_fails_while_renaming_puts_the_labs_table_back(gc2):
    """A failed start includes the new data-file names failing to go in (B7, B8)."""
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.cl.pickup_s = 3

    def hook(text):
        if text.startswith("SetTabText") and "GCHUB_" in text:
            gc2.pc.freeze()                        # ChemStation stops taking commands
    gc2.cs.on_command = hook
    assert gc2.req("run-test", rid="csr_2", qc_name="AF26") == "failed"
    gc2.cs.on_command = None
    gc2.pc.freeze(False)
    gc2.step(3)
    assert _lab_rows(gc2.cs) == before
