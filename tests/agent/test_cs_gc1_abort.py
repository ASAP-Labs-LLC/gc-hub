"""GC-1 abort / step 5.4 fixes (2026-12-08 real GC-1 logs).

On GC-1 (6890 GC, classic 68GC driver with EnableRapidControl=0, SIMDISTB.M):
1. Every run — normal and StopMethod-stopped — runs a 2.00-min hardware POSTRUN
   (120.5 s) plus ~15 s of post-run macro + LoadMethod (~137 s total). The old
   STOP_WAIT_S = 120 timed out 1.9 s before POSTRUN even finished.
2. Stopping mid-run on GC-1's classic 68GC driver can open a modal dialog asking
   whether to return the vial, blocking POSTACQ until answered at the PC. While
   stopping, the agent checks ChemStation's top-level windows (read-only) so live
   progress and any timeout tell the operator there is a prompt to answer at the PC.
3. Right after HandleEndPostSequence sets sequence_on = 0, ChemStation reloads
   SIMDISTB.M (~4 s), briefly making CP busy when phase0 tries to put the lab's
   table back. Phase0 retries briefly instead of giving up for 10 min.
"""
from __future__ import annotations

from gc_agent.chemstation import phase0, progress, seqrunner
from gc_agent.chemstation.cmderrors import Unavailable
from gc_agent.chemstation.macrolink import CP_BUSY
from seqkit import BLANK, QC, TableKit, go
from test_cs_phase0 import Kit


def _done(kit, rid):
    f = kit.final(rid)
    return f is not None and f["state"] in ("done", "failed", "refused")


def _progress_lines(kit, rid):
    return [b.get("progress") for r, b in kit.hub.cs_control_reports
            if r == rid and b.get("progress")]


def test_stop_wait_covers_gc1_two_minute_postrun():
    assert phase0.STOP_WAIT_S >= 300
    assert seqrunner.STOP_WAIT_S >= 300


def test_open_dialog_ignores_missing_or_minimized_main_window():
    from gc_agent.chemstation import cswindows
    # Windows runner with no chemmain.exe, or minimized ChemStation -> NOT a modal dialog
    assert cswindows.open_dialog([]) is None
    main_ok = cswindows.Win(1, "6890 GC (online): Method and Run Control", "WinForms", True, True, 0, 42)
    assert cswindows.open_dialog([main_ok]) is None
    # Modal dialog open over online main window -> reported
    main_dis = cswindows.Win(1, "6890 GC (online): Method and Run Control", "WinForms", True, False, 0, 42)
    dlg = cswindows.Win(2, "Return Vial", "#32770", True, True, 1, 42)
    assert "Return Vial" in (cswindows.open_dialog([main_dis, dlg]) or "")
    assert "disabled" in (cswindows.open_dialog([main_dis]) or "")


def test_phase0_step4_survives_gc1_two_minute_postrun(tmp_path, hub, clock, monkeypatch):
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    kit.p0.dialog_fn = lambda: None
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"

    # Let StopMethod run, then hold ChemStation in POSTRUN for 135 s (GC-1 takes ~137 s)
    orig_stop = kit.cs.stop_method
    postrun_until = [None]

    def gc1_stop():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        postrun_until[0] = clock() + 135.0

    kit.cs.stop_method = gc1_stop
    for _ in range(600):
        if postrun_until[0] is not None and clock() >= postrun_until[0]:
            postrun_until[0] = None
            orig_stop()
        kit.step(dt=2.0)
        if _done(kit, "csr_3"):
            break

    f = kit.final("csr_3")
    assert f is not None and f["state"] == "done", f
    assert f["result"]["restored"] is True
    assert [v for _r, v, _f in kit.cs.injections] == [1]
    said = _progress_lines(kit, "csr_3")
    assert any("post-run" in s.lower() for s in said), said


def test_phase0_step4_names_return_vial_dialog_and_finishes_when_answered(
        tmp_path, hub, clock, monkeypatch):
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    dialog = [None]
    kit.p0.dialog_fn = lambda: dialog[0]
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"

    orig_stop = kit.cs.stop_method
    stop_at = [None]

    def gc1_stop_with_dialog():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        dialog[0] = "the Return Vial window is open at the PC: close it first"
        stop_at[0] = clock()

    kit.cs.stop_method = gc1_stop_with_dialog
    # Person answers the dialog after 60 s, then 2-min POSTRUN finishes at +185 s
    for _ in range(800):
        if stop_at[0] is not None and dialog[0] is not None and clock() >= stop_at[0] + 60.0:
            dialog[0] = None
        if stop_at[0] is not None and clock() >= stop_at[0] + 185.0:
            stop_at[0] = None
            orig_stop()
        kit.step(dt=2.0)
        if _done(kit, "csr_3"):
            break

    f = kit.final("csr_3")
    assert f is not None and f["state"] == "done", f
    assert f["result"]["restored"] is True
    said = _progress_lines(kit, "csr_3")
    assert any("Return Vial" in s and "answer it" in s for s in said), said


def test_phase0_step4_timeout_names_open_dialog(tmp_path, hub, clock, monkeypatch):
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    dialog = [None]
    kit.p0.dialog_fn = lambda: dialog[0]
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"

    def gc1_stop_hung_on_dialog():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        dialog[0] = "the Return Vial window is open at the PC: close it first"

    kit.cs.stop_method = gc1_stop_hung_on_dialog
    for _ in range(900):
        kit.step(dt=2.0)
        if _done(kit, "csr_3"):
            break

    f = kit.final("csr_3")
    assert f is not None and f["state"] == "failed", f
    assert "Return Vial" in f["error"] and "answer it" in f["error"].lower(), f["error"]


def test_phase0_step4_waits_past_5_min_for_sampler_module_error_report(
        tmp_path, hub, clock, monkeypatch):
    """v10.3.1 (GC-1 2026-12-08 18:16-18:23): Sampler Module Error Report stayed
    open ~8 min until answered at the PC; Step 4 waits up to STOP_DIALOG_WAIT_S
    (15 min) and finishes done once answered."""
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    dialog = [None]
    kit.p0.dialog_fn = lambda: dialog[0]
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"

    orig_stop = kit.cs.stop_method
    stop_at = [None]

    def gc1_sampler_popup():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        dialog[0] = "the Sampler Module Error Report window is open at the PC: close it first"
        stop_at[0] = clock()

    kit.cs.stop_method = gc1_sampler_popup
    # Operator answers the pop-up at +480 s (8 min > old 5 min limit)
    for _ in range(900):
        if stop_at[0] is not None and dialog[0] is not None and clock() >= stop_at[0] + 480.0:
            dialog[0] = None
            orig_stop()
        kit.step(dt=2.0)
        if _done(kit, "csr_3"):
            break

    f = kit.final("csr_3")
    assert f is not None and f["state"] == "done", f
    assert f["result"]["restored"] is True
    said = _progress_lines(kit, "csr_3")
    assert any("Sampler Module Error Report" in s and "return the vial" in s for s in said), said


def test_phase0_step4_retries_put_back_when_cp_is_busy_reloading_method(
        tmp_path, hub, clock, monkeypatch):
    monkeypatch.setattr(progress, "MIN_S", 0.0)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    kit.p0.dialog_fn = lambda: None
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"

    # Simulate ChemStation's CP being busy reloading SIMDISTB.M for 10 s after seq_end
    orig_restore = phase0.restore
    busy_calls = [0]

    def flaky_restore(cmd, inst_name):
        busy_calls[0] += 1
        if busy_calls[0] <= 2:
            raise Unavailable(CP_BUSY)
        return orig_restore(cmd, inst_name)

    monkeypatch.setattr(phase0, "restore", flaky_restore)
    for _ in range(400):
        kit.step(dt=2.0)
        if _done(kit, "csr_3"):
            break

    f = kit.final("csr_3")
    assert f is not None and f["state"] == "done", f
    assert f["result"]["restored"] is True
    assert "lab's table is back" in f["detail"]
    assert busy_calls[0] == 3
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "42100"]


def test_owed_put_back_retries_quickly_before_ten_minute_backoff(
        tmp_path, hub, clock, monkeypatch):
    kit = Kit(tmp_path, hub, clock)
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    kit.p0._owe("the test run timed out")

    orig_restore = phase0.restore
    calls = []

    def flaky_restore(cmd, inst_name):
        calls.append(clock())
        if len(calls) == 1:
            raise Unavailable(CP_BUSY)
        return orig_restore(cmd, inst_name)

    monkeypatch.setattr(phase0, "restore", flaky_restore)
    kit.step(dt=1.0)
    assert len(calls) == 1
    assert kit.p0.owed is not None
    # Should retry within 30 s, not wait 10 minutes
    for _ in range(15):
        kit.step(dt=2.0)
        if kit.p0.owed is None:
            break
    assert kit.p0.owed is None
    assert len(calls) == 2
    assert calls[1] - calls[0] <= 30.0


def test_seqrunner_abort_survives_gc1_two_minute_postrun_without_retrying(
        tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.dialog_fn = lambda: None
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    # Advance past ALS_WAIT_S so abort sends immediately
    for _ in range(15):
        kit.step(dt=5.0)

    orig_stop = kit.cs.stop_method
    postrun_until = [None]

    def gc1_stop():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        postrun_until[0] = clock() + 140.0

    kit.cs.stop_method = gc1_stop
    assert kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                      "issued_by": "Ryan"}) == "sent"
    for _ in range(200):
        if postrun_until[0] is not None and clock() >= postrun_until[0]:
            postrun_until[0] = None
            orig_stop()
        kit.step(dt=2.0)
        if any(r == "csr_1" and b["state"] != "accepted" for r, b in kit.hub.cs_control_reports):
            break

    got = [b for r, b in kit.hub.cs_control_reports if r == "csr_1" and b["state"] != "accepted"]
    assert len(got) == 1 and got[0]["state"] == "done", got
    assert kit.typed("StopMethod") == ["StopMethod"]        # never sent a 2nd time during POSTRUN


def test_seqrunner_abort_surfaces_modal_dialog_and_does_not_spam_stopmethod(
        tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    dialog = [None]
    kit.runner.dialog_fn = lambda: dialog[0]
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    for _ in range(15):
        kit.step(dt=5.0)

    def gc1_stop_with_dialog():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        dialog[0] = "the Return Vial window is open at the PC: close it first"

    kit.cs.stop_method = gc1_stop_with_dialog
    assert kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                      "issued_by": "Ryan"}) == "sent"
    for _ in range(200):
        kit.step(dt=2.0)
        if kit.runner.t and kit.runner.t.get("stop_stuck"):
            break

    # Must NOT retry StopMethod while a modal dialog blocks ChemStation
    assert kit.typed("StopMethod") == ["StopMethod"]
    said = [b.get("progress") for r, b in kit.hub.cs_control_reports
            if r == "csr_1" and b.get("progress")]
    assert any("Return Vial" in s for s in said), said
    err = [b for r, b in kit.hub.cs_run_reports if b["state"] == "unknown"]
    assert err and "Return Vial" in err[0]["error"], err
