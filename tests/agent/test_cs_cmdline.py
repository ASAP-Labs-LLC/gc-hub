"""v9.4 (spec §27): the command-line transport. It finds ChemStation's online
window and its one command-line box by the GC-2 rule (class prefix, the
window's bottom 60 px, wide), never by coordinates; types an allowlisted
command into the box (WM_SETTEXT, then Enter posted to the box: no focus, no
mouse), one at a time; and reads answers back through a file ChemStation
writes in the agent's folder. Nothing ever goes to CpWndClass/CpDDEWndClass."""
from __future__ import annotations

import logging
import threading

import pytest

from fakes import fake_cmdline as fk
from gc_agent.chemstation import cmdbuild as cb
from gc_agent.chemstation import cmdline


@pytest.fixture
def cs(clock, tmp_path):
    return fk.FakeCmdChemStation(clock, rows=[{"Vial": 1, "SampleName": "Blank"},
                                              {"Vial": 2, "SampleName": "AF26"}],
                                 answers=(fk.CS_ANSWERS, str(tmp_path / "cs-answers")))


@pytest.fixture
def win(cs):
    return fk.FakeWin32(cs)


@pytest.fixture
def make(win, clock, tmp_path):
    def _make(consent=True, **kw):
        def sleep(s):
            clock.advance(s)
        return cmdline.CmdLine(win, answers_dir=str(tmp_path / "cs-answers"), clock=clock,
                               sleep=sleep, consent_fn=lambda: consent,
                               cs_answers_dir=fk.CS_ANSWERS, **kw)
    return _make


# ── finding the box ─────────────────────────────────────────────────────────
def test_finds_the_one_box(make):
    found = make().find()
    assert (found.top, found.box, found.hidden) == (fk.TOP, fk.BOX, False)
    assert "D7096 (online)" in found.title


def test_finding_sends_nothing(make, win):
    make().find()
    assert win.messages == []


@pytest.mark.parametrize("change, words", [
    (lambda w: w.windows.pop(fk.TOP), "isn't open"),
    (lambda w: w.windows.__setitem__(999, dict(w.windows[fk.TOP])), "2 ChemStation"),
    (lambda w: w.windows[fk.TOP].__setitem__("iconic", True), "minimized"),
    (lambda w: w.windows[fk.TOP].__setitem__("title", "D7096 (offline): x"), "isn't open"),
    (lambda w: w.windows[fk.TOP].__setitem__("exe", "notepad.exe"), "isn't open"),
    (lambda w: w.windows[fk.BOX].__setitem__("rect", (9, 995, 600, 1009)), "command line"),
    (lambda w: w.windows[fk.BOX].__setitem__("rect", (9, 500, 1911, 514)), "command line"),
    (lambda w: w.windows.__setitem__(203, dict(w.windows[fk.BOX])), "2 boxes"),
    (lambda w: w.windows[fk.BOX].__setitem__("cls", "Edit"), "command line"),
])
def test_refuses_with_a_plain_reason_unless_exactly_one(make, win, change, words):
    change(win)
    with pytest.raises(cmdline.Unavailable) as exc:
        make().find()
    assert words in exc.value.reason
    assert win.messages == []


def test_a_hidden_box_is_found_as_hidden(make, cs):
    cs.cmdline_visible = False
    assert make().find().hidden is True


def test_status_says_ok_or_why(make, win):
    t = make()
    assert t.status() == ("ok", None)
    win.windows.pop(fk.TOP)
    state, why = t.status()
    assert state == "not-found" and "isn't open" in why


# ── sending ─────────────────────────────────────────────────────────────────
def test_send_types_into_the_box_and_presses_enter(make, cs, win):
    make().send(cb.run_sequence())
    assert cs.typed == ["RunSequence"]
    assert win.sent_to() == {fk.BOX}
    whats = [w for _h, w, _p in win.messages]
    assert whats[:4] == ["gettext", "settext", "gettext", "enter"]


def test_every_command_is_logged(make, caplog):
    with caplog.at_level(logging.INFO, logger="gc_agent.chemstation.cmdline"):
        make().send(cb.pause_sequence())
    assert any("PauseSequence" in r.getMessage() for r in caplog.records)


def test_only_built_commands_are_sent(make, cs, win):
    t = make()
    with pytest.raises(cmdline.Refused):
        t.send("RunSequence")
    c = cb.run_sequence()
    c.text = "RunSequence; Macro \"x.mac\", go"
    with pytest.raises(cmdline.Refused):
        t.send(c)
    assert cs.typed == [] and win.messages == []


def test_a_change_needs_consent_asked_right_before(make, cs, win):
    with pytest.raises(cmdline.Refused) as exc:
        make(consent=False).send(cb.stop_method())
    assert "remote control" in exc.value.reason
    assert cs.typed == [] and win.messages == []


def test_a_file_command_needs_consent_too(make, cs, tmp_path):
    """Review fix 8: nothing is typed without consent, reads included."""
    with pytest.raises(cmdline.Refused):
        make(consent=False).ask([cb.var("ACQSTATUS$")])
    assert cs.typed == []


def test_someone_typing_is_never_overwritten(make, cs, win):
    cs.box_text = "Print 1+"
    with pytest.raises(cmdline.Busy):
        make().send(cb.run_sequence())
    assert cs.box_text == "Print 1+" and cs.typed == []
    assert [w for _h, w, _p in win.messages] == ["gettext"]


def test_not_taken_clears_the_box(make, cs):
    cs.busy = True
    with pytest.raises(cmdline.NotTaken):
        make(take_timeout_s=2).send(cb.run_sequence())
    assert cs.box_text == "" and cs.typed == []


def test_a_hung_chemstation_is_an_error(make, cs):
    cs.hung = True
    with pytest.raises(cmdline.CmdError):
        make().send(cb.run_sequence())
    assert cs.typed == []


def test_one_command_at_a_time(make, cs):
    t = make()
    seen = []
    cs.on_command = lambda text: seen.append(t._lock.acquire(blocking=False))
    t.send(cb.pause_sequence())
    assert seen == [False]                 # the lock was held while ChemStation took it


def test_a_hidden_box_is_turned_on_through_itself_first(make, cs, win):
    cs.cmdline_visible = False
    make().send(cb.pause_sequence())
    assert cs.typed == ["CmdLine ON", "PauseSequence"]
    assert win.sent_to() == {fk.BOX}


def test_a_box_that_stays_hidden_refuses(make, cs):
    cs.cmdline_visible = False
    cs._cmdline_on = lambda: None            # ChemStation ignores it
    with pytest.raises(cmdline.Unavailable) as exc:
        make().send(cb.pause_sequence())
    assert "command line" in exc.value.reason
    assert cs.typed == ["CmdLine ON"]


# ── reading back through a file ─────────────────────────────────────────────
def test_ask_reads_values_back_through_a_file(make, cs, tmp_path):
    vals = make().ask([cb.var("_InstName$"), cb.var("ACQSTATUS$"), cb.row_count(),
                       cb.cell(2, "SampleName"), cb.cell(2, "Vial")])
    assert vals == ["D7096", "PRERUN", "2", "AF26", "2"]
    assert fk.answer_files(str(tmp_path / "cs-answers")) == []       # cleaned up
    assert cs.files == {}                                             # closed
    assert cs.typed[0].startswith('Open "') and cs.typed[-1].startswith("Close #7")


def test_ask_packs_many_cells_into_few_lines(make, cs):
    exprs = [cb.cell(r, c) for r in (1, 2) for c in ("Vial", "SampleName", "Method", "DataFile")]
    vals = make().ask(exprs)
    assert vals == ["1", "Blank", "D2887", "", "2", "AF26", "D2887", ""]
    prints = [t for t in cs.typed if t.startswith("Print")]
    assert 2 <= len(prints) <= 5 and all(len(t) <= cb.MAX_COMMAND for t in prints)


def test_a_failed_expression_is_named_and_the_file_still_closed(make, cs, tmp_path):
    cs.bad_columns = {"Method"}
    with pytest.raises(cmdline.AnswerMissing) as exc:
        make().ask([cb.cell(1, "Vial"), cb.cell(1, "Method")])
    assert "Method" in exc.value.reason
    assert cs.files == {}
    assert fk.answer_files(str(tmp_path / "cs-answers")) == []


def test_no_answer_in_time(make, cs, tmp_path):
    real = cs._close
    cs._close = lambda n: cs.files.pop(n)            # closes, writes nothing
    with pytest.raises(cmdline.AnswerMissing):
        make(answer_timeout_s=3).ask([cb.var("ACQSTATUS$")])
    cs._close = real
    assert fk.answer_files(str(tmp_path / "cs-answers")) == []


def test_file_numbers_rotate(make, cs):
    t = make()
    t.ask([cb.var("ACQSTATUS$")])
    t.ask([cb.var("ACQSTATUS$")])
    opens = [x for x in cs.typed if x.startswith("Open")]
    assert opens[0].rsplit("#", 1)[1] != opens[1].rsplit("#", 1)[1]


def test_ask_and_send_share_the_lock(make, cs):
    t = make()
    out = []

    def other():
        out.append(t.ask([cb.var("ACQSTATUS$")]))
    th = threading.Thread(target=other)
    th.start()
    th.join(5)
    t.send(cb.pause_sequence())
    assert out == [["PRERUN"]] and cs.typed[-1] == "PauseSequence"


def test_the_answer_folder_must_be_plain(win, clock):
    t = cmdline.CmdLine(win, answers_dir="/tmp/x", clock=clock, sleep=lambda s: None,
                        cs_answers_dir="C:\\Users\\Jos\u00e9\\gc-agent")
    with pytest.raises(cmdline.Refused) as exc:
        t.ask([cb.var("ACQSTATUS$")])
    assert "folder" in exc.value.reason


def test_off_windows_the_transport_is_unavailable(tmp_path, monkeypatch):
    from gc_agent.chemstation import cmdwin
    monkeypatch.setattr("sys.platform", "linux")
    with pytest.raises(cmdwin.NotWindows, match="isn't Windows"):
        cmdwin.RealWin32()
    state, why = cmdline.CmdLine(answers_dir=str(tmp_path)).status()
    assert state == "not-found" and why        # (tests never make the real one: conftest)


def test_only_the_transport_messages_a_window():
    """No module but cmdline.py types into a window (set_text/post_enter), and
    no module but cmdbuild.py makes a Command."""
    import ast
    import pathlib
    root = pathlib.Path(cmdline.__file__).resolve().parents[1]
    for f in root.rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("set_text", "post_enter") \
                    and getattr(node.value, "id", None) not in ("cb", "cmdbuild"):
                assert f.name in ("cmdline.py", "cmdwin.py"), "%s calls %s" % (f, node.attr)
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("Command", "Expr"):
                assert f.name == "cmdbuild.py", "%s makes a %s" % (f, node.func.id)


def test_consent_off_stops_a_readback_after_the_current_command(make, cs):
    """Review fix 8: consent turned off at the PC stops further typing, reads
    included (the Close too), after the command in hand."""
    state = {"consent": True}
    t = make()
    t.consent_fn = lambda: state["consent"]

    def hook(text):
        if text.startswith("Open "):
            state["consent"] = False
    cs.on_command = hook
    with pytest.raises(cmdline.Refused):
        t.ask([cb.cell(r, "SampleName") for r in (1, 2)] + [cb.var("ACQSTATUS$")])
    assert len(cs.typed) == 1 and cs.typed[0].startswith("Open ")


def test_a_read_needs_consent_too(make, cs):
    with pytest.raises(cmdline.Refused):
        make(consent=False).ask([cb.var("ACQSTATUS$")])
    assert cs.typed == []


def test_a_readback_has_a_total_time_cap(make, cs, clock):
    cs.on_command = lambda text: clock.advance(20)      # a slow ChemStation
    t = make()
    with pytest.raises(cmdline.AnswerMissing) as exc:
        t.ask([cb.cell(r, c) for r in (1, 2) for c in ("Vial", "SampleName", "Method",
                                                        "DataFile", "Comment", "SampleType")]
              * 3)
    assert "longer than" in exc.value.reason
    prints = [x for x in cs.typed if x.startswith("Print")]
    assert len(prints) < 9                               # it stopped typing
