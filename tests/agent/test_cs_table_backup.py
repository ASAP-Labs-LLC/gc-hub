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
from gc_agent.chemstation import cmdline, phase0, seqtable

LAB = [{"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "Dilution": 1.0},
       {"Vial": 2, "SampleName": "AF26", "Method": "SIMDISTB", "SampleInfo": "AF26, lot 7"},
       {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB", "Amount": 2.5}]


@pytest.fixture
def gc2(tmp_path, hub, clock):
    k = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "gc2.log", rows=LAB,
                               columns=fk.GC2_COLUMNS, numeric=fk.GC2_NUM,
                               answers=(fk.CS_ANSWERS, str(tmp_path / "a")))
    k.cs, k.win = cs, fk.FakeWin32(cs)
    k.cl._win = k.win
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
def test_discover_finds_gc2s_names_from_row_0(gc2):
    cols = seqtable.discover(gc2.cl)
    assert cols["DataFilename"] == "text" and cols["InjVial"] == "number"
    assert "DataFile" not in cols and "Inj" not in cols and "Comment" not in cols
    assert cols["Dilution"] == "number" and cols["SampleInfo"] == "text"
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


def test_a_second_write_keeps_the_first_copy(gc2):
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M")
    assert [r["SampleName"] for r in _backup(gc2)["rows"]] == ["Blank", "AF26", "42100"]


def test_the_trials_last_step_puts_the_labs_table_back(gc2):
    before = _lab_rows(gc2.cs)
    gc2.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    gc2.req("run-test", rid="csr_2", qc_name="AF26")
    gc2.step(3)
    gc2.req("pause-resume-stop", rid="csr_3", qc_name="AF26")
    gc2.step(20)
    f = gc2.final("csr_3")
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
    assert not os.path.exists(phase0.backup_path(gc2.cl))


def test_the_cli_restores(gc2, clock):
    gc2.req("write-test-table", qc_name="AF26", method="SIMDISTB.M")
    out = io.StringIO()
    code = cmdline.main(["--restore-table"], out=out, cmd_for=lambda c: gc2.cl,
                        log_path=str(gc2.tail.path), clock=clock, sleep=clock.advance)
    assert code == 2 and "--i-am-at-the-pc" in out.getvalue()
    out = io.StringIO()
    code = cmdline.main(["--restore-table", "--i-am-at-the-pc"], out=out,
                        cmd_for=lambda c: gc2.cl, log_path=str(gc2.tail.path), clock=clock,
                        sleep=clock.advance)
    assert code == 0, out.getvalue()
    assert "back" in out.getvalue()
    assert [r["SampleName"] for r in gc2.cs.table] == ["Blank", "AF26", "42100"]


def test_nothing_saves_a_sequence_file():
    for text in ("SaveSequence", 'SaveSequence _SeqPath$, "DEF_GC1.S"', "SaveSeq", "SaveMethod",
                 "SaveSequenceAs", 'Macro "x.mac", go'):
        assert not cb.allowed(text)
    assert not [n for n in dir(cb) if "save" in n.lower()]
