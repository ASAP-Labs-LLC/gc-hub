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
    k.step(5)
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
    k.step(5)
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
