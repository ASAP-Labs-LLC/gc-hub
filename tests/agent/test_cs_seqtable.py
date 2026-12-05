"""v9.4 (spec §27 "How the hub's sequences run"): the hub's run list written
into ChemStation's sequence table (_SEQUENCE[1] "SeqTable1": clear the rows,
insert one per run, set Vial/SampleName/Method/Inj/SampleType/DataFile/
Comment), read back in full and compared: any difference stops everything
and says which row and column."""
from __future__ import annotations

import pytest

from fakes import fake_cmdline as fk
from gc_agent.chemstation import cmdline, seqtable


def run(rid, vial, name, kind="sample", method="D2887.M"):
    return {"id": rid, "vial": vial, "name": name, "kind": kind, "method": method,
            "data_file": "GC2_R%06d" % rid, "instrument_name": "D7096"}


RUNS = [run(1, 1, "Blank", "blank"), run(2, 2, "AF26", "qc"), run(3, 3, "26-1183")]


@pytest.fixture
def cs(clock, tmp_path):
    return fk.FakeCmdChemStation(clock, rows=[{"Vial": 7, "SampleName": "old"}],
                                 answers=(fk.CS_ANSWERS, str(tmp_path / "a")))


@pytest.fixture
def cl(cs, clock, tmp_path):
    return cmdline.CmdLine(fk.FakeWin32(cs), answers_dir=str(tmp_path / "a"), clock=clock,
                           sleep=clock.advance, consent_fn=lambda: True,
                           cs_answers_dir=fk.CS_ANSWERS)


def test_rows_from_runs():
    rows = seqtable.rows_from_runs(RUNS)
    # v9.4: SampleType is left at ChemStation's initial value (never written)
    assert rows[1] == {"Vial": 2, "SampleName": "AF26", "Method": "D2887", "Inj": 1,
                       "DataFile": "GC2_R000002", "Comment": "GC Hub run 2"}


@pytest.mark.parametrize("bad", [dict(vial=0), dict(name='a"b'), dict(method="D2887"),
                                 dict(data_file="x;y"), dict(id=True), dict(kind="other")])
def test_a_bad_run_builds_nothing(bad, cs, cl):
    runs = [dict(RUNS[0], **bad)]
    with pytest.raises(seqtable.TableError):
        seqtable.write_and_check(cl, runs)
    assert cs.typed == []


def test_too_many_rows():
    with pytest.raises(seqtable.TableError):
        seqtable.rows_from_runs([run(i, 1, "Blank", "blank") for i in range(1, 202)])


def test_write_and_check(cs, cl):
    seqtable.write_and_check(cl, RUNS)
    assert [r["SampleName"] for r in cs.table] == ["Blank", "AF26", "26-1183"]
    assert [r["DataFile"] for r in cs.table] == ["GC2_R000001", "GC2_R000002", "GC2_R000003"]
    writes = [t for t in cs.typed if not t.startswith(("Open ", "Print #", "Close #"))]
    assert writes[0] == 'DelTabRow _SEQUENCE[1], "SeqTable1", -1'     # after finding the columns
    assert cs.seq_on == 0 and "RunSequence" not in cs.typed      # written, never run


def test_read_gives_every_row(cs, cl):
    seqtable.write_and_check(cl, RUNS)
    got = seqtable.read(cl)
    assert [g["Vial"] for g in got] == ["1", "2", "3"]
    assert got[2]["Method"] == "D2887" and got[2]["Comment"] == "GC Hub run 3"


def test_a_difference_stops_and_says_where(cs, cl):
    def truncate(text):
        if '"SampleName", "26-1183"' in text:
            cs.box_text = text.replace('"26-1183"', '"26-118"')
    real = cs.enter

    def enter():
        truncate(cs.box_text)
        real()
    cs.enter = enter
    with pytest.raises(seqtable.Mismatch) as exc:
        seqtable.write_and_check(cl, RUNS)
    assert "row 3" in exc.value.reason and "SampleName" in exc.value.reason
    assert "RunSequence" not in cs.typed


def test_a_missing_row_is_a_difference(cs, cl):
    real = cs._ins_row
    calls = []

    def once():
        calls.append(1)
        if len(calls) < 3:
            real()
    cs._ins_row = once
    with pytest.raises(seqtable.TableError):
        seqtable.write_and_check(cl, RUNS)


def test_compare_reads_numbers_and_method_names_loosely():
    rows = seqtable.rows_from_runs(RUNS[:1])
    got = [{"Vial": "1.000000", "SampleName": "Blank", "Method": "d2887.M", "Inj": " 1",
            "SampleType": "1", "DataFile": "GC2_R000001", "Comment": "GC Hub run 1"}]
    assert seqtable.compare(rows, got) == []
    got[0]["DataFile"] = "GC2_R000009"
    assert seqtable.compare(rows, got) == ["row 1 DataFile: wrote GC2_R000001, reads GC2_R000009"]


def test_writing_while_a_sequence_runs_fails(cs, cl):
    cs.seq_on = 1
    with pytest.raises(seqtable.TableError):
        seqtable.write_and_check(cl, RUNS)


def test_a_write_stops_if_chemstations_window_changes(cs, cl):
    """Round 3, A2: the whole write (ready check, columns, rows, readback) goes
    to the window the first command found; a new window part-way stops it."""
    win = cl.win

    def hook(text):
        if text.startswith("DelTabRow") and fk.TOP in win.windows:
            win.windows[500] = win.windows.pop(fk.TOP)
            for w in win.windows.values():
                if w["parent"] == fk.TOP:
                    w["parent"] = 500
    cs.on_command = hook
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.write_and_check(cl, RUNS)
    assert "changed" in exc.value.reason
    assert cs.typed[-1].startswith("DelTabRow")                  # nothing typed after it


def test_a_dialog_mid_write_stops_it(cs, cl):
    win = cl.win
    n = {"set": 0}

    def hook(text):
        if text.startswith("SetTab"):
            n["set"] += 1
            if n["set"] == 2:
                win.windows[fk.TOP]["enabled"] = False
    cs.on_command = hook
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.write_and_check(cl, RUNS)
    assert "dialog" in exc.value.reason
    assert len([t for t in cs.typed if t.startswith("SetTab")]) == 2
