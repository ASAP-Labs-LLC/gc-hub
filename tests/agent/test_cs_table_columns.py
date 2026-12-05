"""Review fixes 3 and 4: the sequence table's columns are found by
enumeration only (``TabHdrVal(…, "NumberOfCol")``, ``TabColName$``,
``TabColType``: 99 = none, never a provoked error), every name checked
against a strict pattern before any command uses it; the lab's table is kept
complete (every column) and exactly (ChemStation itself says each number
reads back equal to the text kept: ``(TabVal(…) = <value>)`` prints 1);
link and internal columns refuse the copy; SeqTable2 must be empty before
any RunSequence."""
from __future__ import annotations

import pytest

from fakes import fake_cmdline as fk
from test_cs_phase0 import Kit
from gc_agent.chemstation import cmdbuild as cb
from gc_agent.chemstation import phase0, seqtable

COLS = dict(fk.GC2_COLUMNS, LimsKField1="", UpdateRF=0)
NUMS = fk.GC2_NUM + ("UpdateRF",)
LAB = [{"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "LimsKField1": "K-1"},
       {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB", "Amount": 2.5, "UpdateRF": 2}]


@pytest.fixture
def k(tmp_path, hub, clock):
    kit = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "c.log", rows=LAB, columns=COLS,
                               numeric=NUMS, answers=(fk.CS_ANSWERS, str(tmp_path / "a")))
    kit.cs, kit.win = cs, fk.FakeWin32(cs)
    kit.cl._win = kit.win
    return kit


def _probes(cs):
    return [t for t in cs.typed if t.startswith("Print #")]


def test_columns_are_found_by_enumeration_only(k):
    cols = seqtable.discover(k.cl)
    assert cols["DataFilename"] == 0 and cols["Vial"] == 1 and cols["LimsKField1"] == 0
    assert list(cols) == list(COLS)                       # every column, in ChemStation's order
    text = " ".join(_probes(k.cs))
    assert "NumberOfCol" in text and "TabColName$" in text and "TabColType" in text
    assert "TabVal(" not in text and "TabText$(" not in text   # nothing provoked to fail


def test_a_column_name_outside_the_pattern_is_never_used(k):
    k.cs.columns = dict(COLS, **{"Bad Name": ""})
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.discover(k.cl)
    assert "Bad Name" in exc.value.reason
    assert not any('"Bad Name"' in t for t in k.cs.typed)


def test_the_kept_table_is_complete_and_goes_back_exactly(k):
    before = [dict(r) for r in k.cs.table]
    rows, kept = phase0.write_test(k.cl, "AF26", "SIMDISTB.M", "D7096")
    saved = phase0._kept(k.cl)
    assert set(saved["columns"]) == set(COLS)
    assert saved["rows"][0]["LimsKField1"] == "K-1" and float(saved["rows"][1]["Amount"]) == 2.5
    assert any(t.startswith("Print #") and "(TabVal(" in t and ") = " in t for t in k.cs.typed)
    assert phase0.restore(k.cl, "D7096") == 2
    assert k.cs.table == before


@pytest.mark.parametrize("code, words", [(5, "a link"), (6, "internal")])
def test_link_and_internal_columns_refuse_the_copy(k, code, words):
    k.cs.types = {"CFSeqLineID": code}
    k.cs.columns = dict(COLS, CFSeqLineID=0)
    with pytest.raises(seqtable.TableError) as exc:
        phase0.write_test(k.cl, "AF26", "SIMDISTB.M", "D7096")
    assert "CFSeqLineID" in exc.value.reason and words in exc.value.reason
    assert not any(t.startswith(("DelTabRow", "InsTabRow", "SetTab")) for t in k.cs.typed)


def test_a_number_that_doesnt_read_back_exactly_refuses_the_copy(k):
    k.cs.table[1]["Amount"] = 0.1234567                   # printed as 0.123457
    with pytest.raises(seqtable.TableError) as exc:
        phase0.write_test(k.cl, "AF26", "SIMDISTB.M", "D7096")
    assert "exactly" in exc.value.reason and "Amount" in exc.value.reason
    assert not any(t.startswith(("DelTabRow", "SetTab")) for t in k.cs.typed)


def test_chemstation_must_answer_the_comparison_as_expected(k):
    k.cs.broken_compare = True
    with pytest.raises(seqtable.TableError) as exc:
        phase0.write_test(k.cl, "AF26", "SIMDISTB.M", "D7096")
    assert "compare" in exc.value.reason


def test_a_fixed_length_name_column_too_short_refuses(k):
    k.cs.types = {"SampleName": -4}
    run = {"id": 5, "vial": 3, "name": "26-1183", "kind": "sample", "method": "SIMDISTB.M",
           "data_file": "GC2_R000005", "instrument_name": "D7096"}
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.write_and_check(k.cl, [run])
    assert "SampleName" in exc.value.reason
    assert not any(t.startswith(("DelTabRow", "SetTab")) for t in k.cs.typed)


def test_seqtable2_must_be_empty(k):
    assert seqtable.second_table_rows(k.cl) == 0
    k.cs.table2 = [{"Vial": 4}]
    assert seqtable.second_table_rows(k.cl) == 1


def test_the_builder_takes_any_safe_name_and_nothing_else():
    assert cb.col_type("LimsKField1").text == 'TabColType(_SEQUENCE[1], "SeqTable1", "LimsKField1")'
    assert cb.col_name(3).text == 'TabColName$(_SEQUENCE[1], "SeqTable1", 3)'
    assert cb.table_dim("SeqTable2", "NumberOfRows").text == \
        'TabHdrVal(_SEQUENCE[1], "SeqTable2", "NumberOfRows")'
    assert cb.same_number(2, "Amount", "2.500000").text == \
        '(TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount") = 2.500000)'
    for bad in ("Bad Name", "a;b", 'x"', "1abc", "", "x" * 33, None):
        with pytest.raises(cb.BadArgument):
            cb.col_type(bad)
    for bad in ("1e5", "1,0", "", "abc"):
        with pytest.raises(cb.BadArgument):
            cb.same_number(2, "Amount", bad)
    with pytest.raises(cb.BadArgument):
        cb.table_dim("SeqTable3", "NumberOfRows")
    with pytest.raises(cb.BadArgument):
        cb.col_name(0)


def test_no_runsequence_while_seqtable2_has_rows(tmp_path, hub, clock):
    from seqkit import BLANK, QC, TableKit, go
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.set_sequence(7)
    kit.cs.table2 = [{"Vial": 9}]
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert "SeqTable2" in kit.hub.cs_run_reports[0][1]["error"]
    assert kit.typed("RunSequence") == []


def test_the_test_run_refuses_while_seqtable2_has_rows(k):
    k.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    k.cs.table2 = [{"Vial": 9}]
    assert k.req("run-test", rid="csr_2", qc_name="AF26") == "refused"
    assert "SeqTable2" in k.final("csr_2")["error"]
    assert "RunSequence" not in k.cs.typed
