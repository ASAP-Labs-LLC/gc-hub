"""GC-2 on 6d0b69f, finding 6: with the Sequence Table window open, CP still
answered the macro's no-op and --ready said Ready; an analyst's OK there
could overwrite a table the hub had just written. Before any table write and
before RunSequence, ChemStation's top-level windows are read (read only):
ready only when its online main window is the one visible window and it is
enabled; the refusal names the window."""
from __future__ import annotations

import pytest

from fakes.cs_windows import MAIN_TITLE, FakeWindows
from gc_agent.chemstation import cswindows as cw
from gc_agent.chemstation import phase0, seqtable


# ── the rule, on GC-2's captured shapes ──────────────────────────────────────
def test_nothing_open_is_ready():
    assert cw.blocking(FakeWindows()()) is None


@pytest.mark.parametrize("title, name", [("Sequence Table: D7096", "Sequence Table"),
                                         ("Sample Info: D7096", "Sample Info"),
                                         ("Edit Method: SIMDISTB.M", "Edit Method")])
def test_a_dialog_open_is_named(title, name):
    w = FakeWindows()
    w.open(title)
    assert cw.blocking(w()) == "the %s window is open at the PC: close it first" % name


def test_a_disabled_main_window_alone_is_not_ready():
    w = FakeWindows()
    w.main.enabled = False
    assert "main window is disabled" in cw.blocking(w())


def test_no_online_main_window_or_two_is_not_ready():
    assert "wasn't found (0" in cw.blocking(FakeWindows(main_title="D7096 (offline)")())
    w = FakeWindows()
    w.open("D7096 (online): Data Analysis", cls=w.main.cls, modal=False)
    assert "wasn't found (2" in cw.blocking(w())


def test_a_visible_window_without_a_title_still_blocks():
    w = FakeWindows()
    w.open("", modal=False)
    assert cw.blocking(w()) == ("a window with no title (class #32770) is open at the PC: "
                                "close it first")


def test_listing_is_only_on_windows(monkeypatch):
    monkeypatch.setattr(cw.sys, "platform", "darwin")
    with pytest.raises(cw.WindowsUnavailable):
        cw.list_windows()


def test_describe_lists_every_window_and_the_verdict():
    w = FakeWindows()
    w.open("Sequence Table: D7096")
    lines = cw.describe(w())
    assert lines[0] == "ChemStation's top-level windows (chemmain.exe): 10, 2 visible"
    assert "visible" in lines[1] and repr(MAIN_TITLE) in lines[1] and "disabled" in lines[1]
    assert "#32770" in lines[2] and "'Sequence Table: D7096'" in lines[2] and "owner 0x10010" in lines[2]
    assert lines[-1] == ("The rule: not ready - the Sequence Table window is open at the PC: "
                         "close it first.")


# ── where it is checked: before any table write, before RunSequence ──────────
@pytest.fixture
def kit(tmp_path, hub, clock):
    from test_cs_phase0 import Kit
    k = Kit(tmp_path, hub, clock)
    k.win = FakeWindows()
    k.cl.windows_fn = k.win
    return k


def test_check_ready_refuses_with_the_sequence_table_open(kit):
    kit.win.open("Sequence Table: D7096")
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.check_ready(kit.cl, "D7096")
    assert "the Sequence Table window is open at the PC: close it first" in exc.value.reason


def test_the_test_table_isnt_written_while_a_window_is_open(kit):
    kit.win.open("Sample Info: D7096")
    before = list(kit.cs.typed)
    with pytest.raises(seqtable.TableError) as exc:
        phase0.write_test(kit.cl, "AF26", "SIMDISTB.M", "D7096")
    assert "Sample Info" in exc.value.reason
    assert not any(t.startswith(("DelTabRow", "InsTabRow", "SetTab"))
                   for t in kit.cs.typed[len(before):])


def test_the_windows_are_read_again_right_before_runsequence(kit):
    phase0.write_test(kit.cl, "AF26", "SIMDISTB.M", "D7096")
    reads = kit.win.reads
    seqtable.check_ready(kit.cl, "D7096")
    assert kit.win.reads > reads


def test_a_window_list_that_fails_refuses(kit):
    def broken():
        raise cw.WindowsUnavailable("EnumWindows failed (error 5)")
    kit.cl.windows_fn = broken
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.check_ready(kit.cl, "D7096")
    assert "EnumWindows failed" in exc.value.reason


# ── the probe: --ready says it, --windows lists them ─────────────────────────
def test_ready_names_the_open_window(tmp_path, clock, monkeypatch):
    from test_cs_macroprobe import Env
    w = FakeWindows()
    monkeypatch.setattr(cw, "chemstation_windows", w)
    env = Env(tmp_path, clock)
    env.start()
    code, out = env.run("--ready")
    assert code == 0 and "ChemStation's windows: only its online main window" in out, out
    w.open("Sequence Table: D7096")
    code, out = env.run("--ready")
    assert code == 1
    assert "the Sequence Table window is open at the PC: close it first" in out


def test_windows_lists_chemstations_windows_read_only(tmp_path, clock, monkeypatch):
    from test_cs_macroprobe import Env
    w = FakeWindows()
    monkeypatch.setattr(cw, "chemstation_windows", w)
    env = Env(tmp_path, clock)
    code, out = env.run("--windows")
    assert code == 0, out
    assert "ChemStation's top-level windows (chemmain.exe): 9, 1 visible" in out
    assert "The rule: ready" in out
    assert env.cs.typed == []                           # nothing sent, no macro needed
    w.open("Sequence Table: D7096")
    code, out = env.run("--windows")
    assert code == 1 and "not ready - the Sequence Table window" in out


def test_after_a_run_the_post_run_report_is_inside_the_main_window_so_ready():
    """GC-2's Part B (B2, 2026-12-07): after the blank, ChemStation's post-run report
    was a pane inside the main window, not a window of its own: 29 top-level windows,
    only the main one visible and enabled. Ready."""
    w = FakeWindows()                               # GC-2's shape after a run: unchanged
    w.hidden.extend(cw.Win(0x40000 + i, "", "Afx:00400000:8", False, True, 0, 4242)
                    for i in range(20))             # 29 in all
    wins = w()
    assert len(wins) == 29 and sum(1 for x in wins if x.visible) == 1
    assert cw.blocking(wins) is None


# ── v10.2.1: bring ChemStation into focus before operating on it ─────────────
def test_minimized_main_window_is_blocking_but_not_open_dialog():
    w = FakeWindows(minimized=True, foreground=False)
    wins = w()
    assert "minimized" in cw.blocking(wins)
    assert cw.open_dialog(wins) is None


def test_bring_to_front_restores_minimized_and_focuses_unfocused():
    w = FakeWindows(minimized=True, foreground=False)
    sleeps = []
    res = cw.bring_to_front(windows_fn=w, focus_fn=w.make_focus(True), sleep_fn=sleeps.append)
    assert res == {"status": "focused", "changed": True, "detail": None}
    assert w.focus_calls == [(w.main.hwnd, True)]
    assert sleeps == [cw.FOCUS_SETTLE_S]
    assert not w.main.minimized and w.main.foreground

    # Already focused: no Win32 focus call or settle sleep needed
    res2 = cw.bring_to_front(windows_fn=w, focus_fn=w.make_focus(True), sleep_fn=sleeps.append)
    assert res2 == {"status": "already_focused", "changed": False, "detail": None}
    assert len(w.focus_calls) == 1 and len(sleeps) == 1


def test_bring_to_front_does_not_steal_focus_when_dialog_is_open():
    w = FakeWindows(foreground=False)
    w.open("Sequence Table: D7096")
    res = cw.bring_to_front(windows_fn=w, focus_fn=w.make_focus(True))
    assert res["status"] == "dialog" and not res["changed"]
    assert "Sequence Table" in res["detail"]
    assert w.focus_calls == []


def test_check_ready_brings_unfocused_chemstation_to_front_before_cp_check(kit):
    kit.win.main.foreground = False
    kit.cl.focus_fn = kit.win.make_focus(True)
    seqtable.check_ready(kit.cl, "D7096")
    assert kit.win.focus_calls == [(kit.win.main.hwnd, False)]
    assert kit.win.main.foreground is True


def test_check_ready_restores_minimized_chemstation_and_proceeds(kit):
    kit.win.main.minimized = True
    kit.win.main.foreground = False
    kit.cl.focus_fn = kit.win.make_focus(True)
    seqtable.check_ready(kit.cl, "D7096")
    assert kit.win.focus_calls == [(kit.win.main.hwnd, True)]
    assert kit.win.main.minimized is False and kit.win.main.foreground is True


def test_check_ready_reports_clear_error_when_minimized_cannot_be_restored(kit):
    kit.win.main.minimized = True
    kit.win.main.foreground = False
    kit.cl.focus_fn = kit.win.make_focus(False)
    with pytest.raises(seqtable.NotReady) as exc:
        seqtable.check_ready(kit.cl, "D7096")
    assert "ChemStation is minimized on the GC PC" in exc.value.reason
    assert "nothing was written" in exc.value.reason


def test_check_ready_reports_focus_error_when_unfocused_and_cp_busy(kit, monkeypatch):
    kit.win.main.foreground = False
    kit.cl.focus_fn = kit.win.make_focus(False)
    monkeypatch.setattr(kit.cl, "cp_idle", lambda: False)
    with pytest.raises(seqtable.NotReady) as exc:
        seqtable.check_ready(kit.cl, "D7096")
    assert "not in focus on the GC PC" in exc.value.reason
    assert "nothing was written" in exc.value.reason


def test_send_brings_chemstation_to_front_before_running_command(kit):
    from gc_agent.chemstation import cmdbuild as cb
    kit.win.main.foreground = False
    kit.cl.focus_fn = kit.win.make_focus(True)
    kit.cl.send(cb.clear_rows())
    assert kit.win.focus_calls == [(kit.win.main.hwnd, False)]
    assert kit.win.main.foreground is True


def test_send_many_upgrades_busy_to_focus_error_when_unfocused(kit, monkeypatch):
    from gc_agent.chemstation import cmdbuild as cb, cmderrors, macrolink as ml
    kit.win.main.foreground = False
    kit.cl.focus_fn = kit.win.make_focus(False)
    ans = ml._Answer()
    ans.status["0001"] = ["BUSY"]
    monkeypatch.setattr(kit.cl, "_roundtrip", lambda lines, changes, cap=None: (
        kit.cl.ensure_focus(), (ans, ["0001"]))[1])
    with pytest.raises(cmderrors.Busy) as exc:
        kit.cl.send_many([cb.clear_rows()])
    assert "not in focus on the GC PC" in exc.value.reason

