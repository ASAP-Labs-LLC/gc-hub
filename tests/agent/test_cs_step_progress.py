"""v9.5.1: a step's progress while it runs (Ryan on GC-2: "Spiny wheel while waiting
for 'read chemstation table' it took long and I thought it errored out"). The agent
says what it is doing, in plain words with counts, as each command file comes back."""
from __future__ import annotations

from fakes.macro_pc import MacroPC
from gc_agent.chemstation import cmdbuild as cb, macrolink as ml, phase0, seqtable

ROWS = [{"Vial": i, "SampleName": "S%d" % i, "Method": "SIMDISTB"} for i in range(1, 61)]


def _link(tmp_path, clock, rows=ROWS):
    pc = MacroPC(tmp_path, clock, rows=rows)
    link = pc.link()
    said = []
    link.progress = said.append
    return pc, link, said


def test_a_table_read_says_which_row_it_has_reached(tmp_path, clock):
    pc, link, said = _link(tmp_path, clock)
    cols = ("Vial", "SampleName", "Method")
    seqtable.read(link, 60, columns=cols)
    assert said and said[-1] == "Reading ChemStation's table: row 60 of 60"
    rows = [int(s.split("row ")[1].split(" of")[0]) for s in said]
    assert rows == sorted(rows) and len(said) >= 2               # said as files come back


def test_the_words_name_the_phase_the_caller_gives(tmp_path, clock):
    pc, link, said = _link(tmp_path, clock)
    with link.phase("Keeping a copy of the lab's table", "row", 60, per=3):
        link.ask([cb.cell(1 + i // 3, "Vial", number=True) for i in range(180)])
    assert said[-1] == "Keeping a copy of the lab's table: row 60 of 60"


def test_commands_say_how_many_have_gone_in(tmp_path, clock):
    pc, link, said = _link(tmp_path, clock)
    total = ml.BATCH_C + 25
    cmds = [cb.set_text(1 + i % 60, "SampleName", "N%d" % i) for i in range(total)]
    with link.phase("Writing the test table", "command", total):
        link.send_many(cmds)
    assert said[-1] == "Writing the test table: %d of %d commands" % (total, total)
    assert "Writing the test table: %d of %d commands" % (ml.BATCH_C, total) in said


def test_no_progress_hook_says_nothing_and_changes_nothing(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=ROWS)
    link = pc.link()
    assert link.progress is None
    assert len(seqtable.read(link, 60, columns=("Vial",))) == 60


def test_a_hook_that_fails_never_stops_the_step(tmp_path, clock):
    pc, link, said = _link(tmp_path, clock)

    def broken(text):
        raise RuntimeError("the hub is down")
    link.progress = broken
    assert len(seqtable.read(link, 60, columns=("Vial",))) == 60


def test_a_put_back_says_its_rows(tmp_path, hub, clock):
    from test_cs_table_fast import k as _k  # noqa: F401
    from test_cs_table_fast import COLS, LAB, NUMS
    from test_cs_phase0 import Kit
    from fakes import fake_cmdline as fk
    kit = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "c.log", rows=LAB, columns=COLS,
                               numeric=NUMS)
    kit.cs = kit.pc.cs = kit.pc.mac.cs = cs
    said = []
    kit.cl.progress = said.append
    phase0.write_test(kit.cl, "AF26", "SIMDISTB.M", "D7096")
    assert "Keeping a copy of the lab's table: row 60 of 60" in said
    assert any(s.startswith("Writing the test table") for s in said)
    assert any(s.startswith("Reading it back: row") for s in said)
    del said[:]
    phase0.restore(kit.cl, "D7096")
    rows = [s for s in said if s.startswith("Putting the lab's table back: row")]
    assert rows and rows[-1] == "Putting the lab's table back: row 60 of 60"
    nums = [int(s.split("row ")[1].split(" of")[0]) for s in rows]
    assert nums == sorted(nums)
    assert any(s.startswith("Checking every number: ") for s in said)


# ── the hub hears it while the step runs ──────────────────────────────────────
def test_a_steps_progress_reaches_the_hub_while_it_runs(tmp_path, hub, clock, monkeypatch):
    from gc_agent.chemstation import progress
    from test_cs_phase0 import Kit
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    assert kit.req("read-table") == "done"
    mine = [b for r, b in hub.cs_control_reports if r == "csr_1"]
    progress_bodies = [b for b in mine if b.get("progress")]
    assert progress_bodies, mine
    assert all(b["state"] == "accepted" for b in progress_bodies)
    assert progress_bodies[-1]["progress"].startswith("Reading ChemStation's table: row 2 of 2")
    assert kit.cl.progress is None                          # only while the step runs


def test_a_hub_that_refuses_progress_never_stops_the_step(tmp_path, hub, clock, monkeypatch):
    from gc_agent.chemstation import progress
    from test_cs_phase0 import Kit
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    kit = Kit(tmp_path, hub, clock)
    hub.cs_control_script["csr_1"] = [(200, {"ok": True})] + [(400, {"error": "no"})] * 50
    assert kit.req("read-table") == "done"


def test_the_poster_sends_only_the_newest_and_nothing_after_close():
    import threading
    from gc_agent.chemstation import progress
    sent, gate, entered = [], threading.Event(), threading.Event()

    def post(text):
        entered.set()
        gate.wait(2)
        sent.append(text)
    p = progress.Poster(post, min_s=0.0)
    p("a")
    assert entered.wait(2)                       # "a" is being posted
    p("b")
    p("c")
    gate.set()
    p.close(wait=2.0)
    assert sent[0] == "a" and sent[-1] == "c" and "b" not in sent
    p("d")
    assert "d" not in sent


def test_the_test_runs_progress_says_what_is_running(tmp_path, hub, clock, monkeypatch):
    from gc_agent.chemstation import progress
    from test_cs_phase0 import Kit, _done
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("run-test", rid="csr_2", qc_name="AF26") == "sent"
    for _ in range(1000):
        kit.step(dt=5.0)
        if _done(kit, "csr_2"):
            break
    import time
    time.sleep(0.2)
    said = [b["progress"] for r, b in hub.cs_control_reports if r == "csr_2" and b.get("progress")]
    assert "The blank (vial 1) is running" in said
    assert "The QC sample (vial 2) is running; ChemStation stops by itself after it" in said
    assert kit.cl.progress is None


def test_a_hub_blocks_writing_is_said_on_its_run(tmp_path, hub, clock, monkeypatch):
    import time
    from gc_agent.chemstation import progress
    from seqkit import BLANK, QC, TableKit, go
    from test_cs_seqrunner import _seq
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: k.typed("RunSequence") == ["RunSequence"])
    time.sleep(0.2)
    said = [b["progress"] for r, b in hub.cs_run_progress]
    assert any(s.startswith("Writing the hub's block") for s in said), said
    assert any(s.startswith("Reading it back: row") for s in said), said
    assert all(r == BLANK["id"] for r, b in hub.cs_run_progress)
    assert not any(b.get("state") == "progress" for r, b in hub.cs_run_reports)
    assert k.runner.cmd.progress is None
