"""The re-review of a07ae33: four items, each a probe turned into a test that
failed before its fix."""
from __future__ import annotations

import pytest

from fakes.macro_pc import MacroPC
from gc_agent.chemstation import cmdbuild as cb, macroinstall as mi, macrolink as ml
from gc_agent.chemstation import phase0, seqtable
from gc_agent.chemstation.cmderrors import Refused

from test_cs_review_25a9af7 import OLD_MAC


# ── N1: a put-back is never marked done after its strict compare failed ──────
def _kit(tmp_path, hub, clock):
    from fakes import fake_cmdline as fk
    from test_cs_phase0 import Kit
    from test_cs_table_fast import COLS, LAB, NUMS
    kit = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "c.log", rows=LAB, columns=COLS,
                               numeric=NUMS)
    kit.cs = kit.pc.cs = kit.pc.mac.cs = cs
    phase0.write_test(kit.cl, "AF26", "SIMDISTB.M", "D7096")
    return kit


def test_a_left_cell_strictly_different_is_set_and_compared_again(tmp_path, hub, clock,
                                                                  monkeypatch):
    """The reviewer's probe: this ChemStation's row 0 holds a Multiplier that reads "1"
    (six decimals) but isn't 1. Left as inserted, the strict compare failed, the lenient
    re-diff found nothing, and the put-back was marked done."""
    kit = _kit(tmp_path, hub, clock)
    kit.cs.columns = dict(kit.cs.columns, Multiplier=1.0000001)
    calls = []
    real = phase0._check_put_back

    def spy(cl, k):
        try:
            real(cl, k)
            calls.append("ok")
        except seqtable.TableError as exc:
            calls.append(exc.reason)
            raise
    monkeypatch.setattr(phase0, "_check_put_back", spy)
    assert phase0.restore(kit.cl, "D7096") == 60
    assert len(calls) == 2 and "isn't exactly 1" in calls[0] and calls[1] == "ok"
    assert all(r["Multiplier"] == 1 for r in kit.cs.table)            # the kept 1, set
    assert kit.cs.typed.count('DelTabRow _SEQUENCE[1], "SeqTable1", -1') == 2   # never again


def test_a_compare_that_cant_be_trusted_never_marks_the_put_back_done(tmp_path, hub, clock):
    kit = _kit(tmp_path, hub, clock)
    kit.cs.broken_compare = True                     # GCHubEq(1, 2) reads 1
    with pytest.raises(seqtable.TableError):
        phase0.restore(kit.cl, "D7096")
    assert not phase0._kept(kit.cl).get("restored_at")


def test_fix_left_always_ends_with_the_callers_compare(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1, "SampleName": "A"}])
    link = pc.link()
    rows = [{"Vial": 1, "SampleName": "A"}]
    sets, checks = [], []
    seqtable.fix_left(link, rows, None, [(1, "Vial")], "D7096", sets.append,
                      lambda: checks.append(1))
    assert sets == [[(1, "Vial")]] and checks == [1]   # nothing differed leniently: all left


# ── N2: the runner's clear is retried, and its own rows are never "someone's" ──
def _kit2(tmp_path, hub, clock):
    from seqkit import TableKit
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    return k


def _dels(k):
    return [t for t in k.pc.cs.typed if t.startswith("DelTabRow")]


def test_rows_left_under_a_window_at_the_blocks_end_are_cleared_once_it_closes(tmp_path, hub,
                                                                               clock):
    from seqkit import BLANK, QC, go
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: k.cs.seq_on == 1)
    assert k.run_until(lambda: len(k.cs.injections) == 2 and k.cs.phase == "postrun")
    k.pc.windows.open("Sequence Table: D7096")          # someone looks at the finished table
    assert k.run_until(lambda: k.runner.t is None)
    k.step(5)
    assert len(k.cs.table) == 2                          # not under the window
    k.pc.windows.close()
    k.step(13)                                           # tried at most once a minute
    assert k.cs.table == [] and len(_dels(k)) == 2


def test_partial_rows_left_under_a_window_are_the_hubs_own_then_cleared(tmp_path, hub, clock):
    from seqkit import BLANK, QC, go
    from gc_agent.chemstation import seqrunner
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    hit = []

    def person(text):
        if text.startswith("SetTab") and not hit:
            hit.append(1)
            k.pc.dialog(True)                              # a modal dialog: CP stops answering
            k.pc.windows.open("Edit Method: SIMDISTB.M")
    k.pc.cs.on_command = person
    _seq(k, go(BLANK, [QC]))
    k.run_until(lambda: any(s == "refused" for _r, s in k.reports()), limit=50)
    assert 0 < len(k.cs.table)
    words = k.runner._not_ours()
    assert words != seqrunner.SOMEONES and "hub's own unfinished rows" in words
    k.pc.dialog(False)
    k.pc.windows.close()                                   # the person is done
    k.step(13)                                             # tried at most once a minute
    assert k.cs.table == [] and k.runner._not_ours() is None


def test_rows_someone_changed_meanwhile_are_never_cleared(tmp_path, hub, clock):
    from seqkit import BLANK, QC, go
    from gc_agent.chemstation import seqrunner
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: len(k.cs.injections) == 2 and k.cs.phase == "postrun")
    k.pc.windows.open("Sequence Table: D7096")
    assert k.run_until(lambda: k.runner.t is None)
    k.cs.table[0]["SampleName"] = "theirs"                # the person's own edit, then OK
    k.pc.windows.close()
    k.step(5)
    assert k.cs.table[0]["SampleName"] == "theirs" and len(_dels(k)) == 1
    assert k.runner._not_ours() == seqrunner.SOMEONES


def test_a_clear_left_pending_survives_an_agent_restart(tmp_path, hub, clock):
    from seqkit import BLANK, QC, go
    from gc_agent.chemstation.seqrunner import SeqRunner
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: len(k.cs.injections) == 2 and k.cs.phase == "postrun")
    k.pc.windows.open("Sequence Table: D7096")
    assert k.run_until(lambda: k.runner.t is None)
    r = k.runner
    k.runner = SeqRunner(r.outbox, r.ledger, r.client_fn, r.cmd, r.consent_fn, r.block_fn,
                         r.inst_name_fn, clock=clock)
    k.pc.windows.close()
    k.step(5)
    assert k.cs.table == [] and len(_dels(k)) == 2


# ── N3: the capability is the one judged under agent.lock ─────────────────────
def test_a_multi_command_file_is_refused_unless_the_judged_heartbeat_says_skip(tmp_path, clock,
                                                                              monkeypatch):
    monkeypatch.setattr(mi, "TEMPLATE", str(OLD_MAC))
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1}, {"Vial": 2}])
    link = pc.link()
    before = sorted(p.name for p in pc.box.iterdir())
    with pytest.raises(ml.NoSkip) as exc:
        link._roundtrip([("C", cb.set_text(1, "SampleName", "A").text),
                         ("C", cb.set_text(2, "SampleName", "B").text)], True)
    assert isinstance(exc.value, Refused)
    assert sorted(p.name for p in pc.box.iterdir()) == before      # nothing written


def test_send_many_sends_one_a_file_when_the_macro_changed_under_it(tmp_path, clock,
                                                                    monkeypatch):
    monkeypatch.setattr(mi, "TEMPLATE", str(OLD_MAC))
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1}, {"Vial": 2}])
    link = pc.link()
    real, calls = link.heartbeat, []

    def hb():
        h = real()
        calls.append(1)
        if len(calls) == 1 and h is not None:
            h.caps = ["skip"]                            # read before the lock: a newer macro
        return h
    link.heartbeat = hb
    sent = []
    link.on_sent = sent.append
    link.send_many([cb.set_text(1, "SampleName", "A"), cb.set_text(2, "SampleName", "B")])
    assert [len(s["commands"]) for s in sent] == [1, 1]
    assert [r["SampleName"] for r in pc.cs.table] == ["A", "B"]


# ── N4: a Rename that reports an error but did rename ends no loop ───────────
def test_a_rename_that_said_error_but_renamed_is_not_tried_again(tmp_path, clock):
    from test_cs_macro_loop import Env
    env = Env(tmp_path, clock)
    env.start()
    env.mac.rename_lies = {"ans-000006.tmp": 1}
    env.write(6, ["Q _InstName$"])
    env.mac.advance(6)
    assert env.has("ans-000006.txt") and env.mac.busy("GCHUB")
    assert env.mac.rename_calls.count("ans-000006.tmp") == 1


# ── the quick-check of b890030: four leftovers ────────────────────────────────
def _left_after_block(tmp_path, hub, clock):
    from seqkit import BLANK, QC, go
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: len(k.cs.injections) == 2 and k.cs.phase == "postrun")
    k.pc.windows.open("Sequence Table: D7096")
    assert k.run_until(lambda: k.runner.t is None)
    return k


def test_appended_row_left_alone(tmp_path, hub, clock):
    """B8: a person's row appended to the hub's left block makes the table theirs."""
    k = _left_after_block(tmp_path, hub, clock)
    k.cs.table.append(dict(k.cs.columns, Vial=9, SampleName="theirs"))
    k.pc.windows.close()
    k.step(5)
    assert len(k.cs.table) == 3 and len(_dels(k)) == 1


def test_an_edit_back_to_row_0s_value_in_a_whole_block_is_left_alone(tmp_path, hub, clock):
    """The block was written and read back whole, so only an exact match is the hub's:
    a person moving the QC to vial 1 (row 0's value) is their edit."""
    k = _left_after_block(tmp_path, hub, clock)
    assert k.cs.table[1]["Vial"] != k.cs.columns["Vial"]
    k.cs.table[1]["Vial"] = k.cs.columns["Vial"]
    k.pc.windows.close()
    k.step(5)
    assert len(k.cs.table) == 2 and len(_dels(k)) == 1


def test_a_whole_block_trimmed_to_its_first_row_is_left_alone(tmp_path, hub, clock):
    k = _left_after_block(tmp_path, hub, clock)
    del k.cs.table[1:]                                     # the person deletes the QC row
    k.pc.windows.close()
    k.step(5)
    assert len(k.cs.table) == 1 and len(_dels(k)) == 1


def test_n3_the_check_under_agent_lock_decides(tmp_path, clock, monkeypatch):
    """B4: the heartbeat judged before agent.lock says "skip", the one judged under it
    doesn't: one command a file, and nothing after the failure."""
    monkeypatch.setattr(mi, "TEMPLATE", str(OLD_MAC))
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1, "SampleName": "lab1"},
                                        {"Vial": 2, "SampleName": "lab2"}])
    link = pc.link()
    real_hb, n = link.heartbeat, {"status": 0}
    real_status = link.status

    def _skip(h):
        if h is not None:
            h.caps = ["skip"]
        return h

    def status():
        n["status"] += 1
        if n["status"] == 1:                       # the _ready before agent.lock
            link.heartbeat = lambda: _skip(real_hb())
            try:
                return real_status()
            finally:
                link.heartbeat = real_hb
        return real_status()
    link.status = status
    link.heartbeat = lambda: _skip(real_hb())      # the sizing read says skip too
    sent = []
    link.on_sent = sent.append
    with pytest.raises(ml.CmdError):
        link.send_many([cb.set_text(1, "SampleName", "A"), cb.set_text(200, "SampleName", "B"),
                        cb.set_text(2, "SampleName", "C")])
    assert sent and all(len(s["commands"]) == 1 for s in sent)
    assert pc.cs.table[1]["SampleName"] == "lab2"   # nothing after the failure


def test_a_pending_clear_is_tried_about_once_a_minute_and_warned_once(tmp_path, hub, clock,
                                                                      caplog):
    """Item 1: with the clear pending, the sequence off and no window open, but ChemStation
    not allowing a sequence (a person's single run being set up), the runner read the whole
    table every pass: about 48 read files a minute, and a warning each time."""
    import logging
    k = _left_after_block(tmp_path, hub, clock)
    k.pc.windows.close()
    k.cs.dialog_open = True                                # StartSequenceAllowed() 0, seq off
    sent = []
    k.runner.cmd.on_sent = sent.append
    caplog.clear()                                         # the block's own end said once
    with caplog.at_level(logging.WARNING, logger="gc_agent.chemstation.seqrunner"):
        k.step(24)                                         # 24 passes of 5 s = 2 min
    files = [s for s in sent if s["lines"]]
    assert len(files) <= 3 * 4                              # about once a minute, a few files
    assert sum(1 for r in caplog.records if "not emptying" in r.getMessage()) == 1
    k.cs.dialog_open = False
    k.step(13)                                             # within the next minute
    assert k.cs.table == []


def test_a_pending_clear_waits_while_the_log_shows_chemstation_busy(tmp_path, hub, clock):
    k = _left_after_block(tmp_path, hub, clock)
    k.pc.windows.close()
    k.cs._acq("RUN")                                      # a run started at the PC
    sent = []
    k.runner.cmd.on_sent = sent.append
    k.step(6)
    assert sent == [] and len(k.cs.table) == 2


# ── item 4: --status says whether the macro takes several commands a file ─────
def test_status_says_whether_the_macro_batches(tmp_path, clock, monkeypatch):
    from test_cs_macroprobe import Env
    env = Env(tmp_path, clock)
    env.start()
    code, out = env.run("--status")
    assert code == 0 and "Batching: on" in out
    monkeypatch.setattr(mi, "TEMPLATE", str(OLD_MAC))
    (tmp_path / "old").mkdir()
    env2 = Env(tmp_path / "old", clock)
    env2.start()
    code, out = env2.run("--status")
    assert code == 0 and "Batching: off" in out and "one command a file" in out


# ── the final check of 600ff3a ────────────────────────────────────────────────
def _partial_left(tmp_path, hub, clock):
    from seqkit import BLANK, QC, go
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    hit = []

    def person(text):
        if text.startswith("SetTab") and not hit:
            hit.append(1)
            k.pc.dialog(True)
            k.pc.windows.open("Edit Method: SIMDISTB.M")
    k.pc.cs.on_command = person
    _seq(k, go(BLANK, [QC]))
    k.run_until(lambda: any(s == "refused" for _r, s in k.reports()), limit=50)
    return k


def test_a_block_offered_inside_the_minute_after_the_window_closes_runs(tmp_path, hub, clock):
    """Item 1: readiness has just passed when _not_ours finds the hub's own unfinished
    rows, so they are emptied right there, not a minute later: the block runs."""
    from seqkit import BLANK, QC, go
    from test_cs_seqrunner import _seq
    k = _partial_left(tmp_path, hub, clock)
    k.step(3)                                     # a try while the window is still open
    k.pc.dialog(False)
    k.pc.windows.close()
    n0 = len(k.hub.cs_run_reports)
    _seq(k, go(BLANK, [QC]))                      # the hub offers the block again
    for _ in range(6):
        k.step()
    assert k.typed("RunSequence") == ["RunSequence"]
    assert not [b for _r, b in k.hub.cs_run_reports[n0:] if b["state"] == "refused"]


def test_the_hubs_own_rows_that_cant_be_emptied_yet_say_when_they_were_left(tmp_path, hub,
                                                                            clock):
    """If the clear right there fails, the words say when the rows were left, never as if
    the window were still open."""
    k = _partial_left(tmp_path, hub, clock)
    k.pc.dialog(False)
    k.pc.windows.close()
    k.cs.dialog_open = True                       # ChemStation allows no start just now
    words = k.runner._not_ours()
    assert "hub's own unfinished rows" in words
    assert "left when the Edit Method window was open" in words
    assert "window is open at the PC" not in words


def test_a_row_appended_to_partial_rows_is_left_alone(tmp_path, hub, clock):
    """B8 for a write that stopped part-way."""
    k = _partial_left(tmp_path, hub, clock)
    assert len(k.cs.table) == 2                       # every row inserted, cells not all set
    k.cs.table.append(dict(k.cs.columns, Vial=9, SampleName="theirs"))
    k.pc.dialog(False)
    k.pc.windows.close()
    k.step(30)
    assert len(k.cs.table) == 3 and k.cs.table[2]["SampleName"] == "theirs"


def test_a_block_written_whole_then_refused_is_saved_whole(tmp_path, hub, clock, monkeypatch):
    """C3: refused after the write and its readback (a window before RunSequence)."""
    import json
    from seqkit import BLANK, QC, go
    from gc_agent.chemstation import seqrunner
    from test_cs_seqrunner import _seq
    k = _kit2(tmp_path, hub, clock)
    real = seqtable.check_second_table

    def opens(cl):
        k.pc.windows.open("Sequence Table: D7096")
        return real(cl)
    monkeypatch.setattr(seqtable, "check_second_table", opens)
    _seq(k, go(BLANK, [QC]))
    k.run_until(lambda: any(s == "refused" for _r, s in k.reports()), limit=50)
    p = json.loads(k.runner.ledger.get_kv(seqrunner.KV_CLEAR))
    assert p["whole"] is True


def test_a_new_pending_record_resets_the_throttle(tmp_path, hub, clock):
    """C7: a new record is tried at the next pass, never after an old record's minute."""
    k = _left_after_block(tmp_path, hub, clock)
    k.step(2)                                     # tried with the window open: a minute's wait
    assert k.runner._clear_next > clock()
    k.runner._clear_warned = True
    rows = [{"Vial": r["Vial"], "SampleName": r["SampleName"]} for r in k.cs.table]
    k.runner._set_pending(rows, {"Vial": 3, "SampleName": -40}, "the test", whole=True)
    assert k.runner._clear_next == 0.0 and k.runner._clear_warned is False
    k.pc.windows.close()
    k.step(1)
    assert k.cs.table == []


def test_a_block_written_over_the_hubs_left_rows_drops_their_record(tmp_path, hub, clock,
                                                                   caplog):
    """Item 3: the hub's next block written over its own left rows (inside the minute) drops
    their record, so no later try calls the new block "someone's now"."""
    import logging
    from seqkit import BLANK, QC, go
    from gc_agent.chemstation import seqrunner
    from test_cs_seqrunner import _seq
    k = _left_after_block(tmp_path, hub, clock)
    k.step(2)                                     # tried with the window open
    k.pc.windows.close()
    _seq(k, go(BLANK, [QC]))                      # the next block, inside the minute
    with caplog.at_level(logging.WARNING, logger="gc_agent.chemstation.seqrunner"):
        assert k.run_until(lambda: k.typed("RunSequence") == ["RunSequence"] * 2, limit=50)
        assert k.runner.ledger.get_kv(seqrunner.KV_CLEAR) in (None, "")
        k.step(30)
    assert not any("someone's now" in r.getMessage() for r in caplog.records)
