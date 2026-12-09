"""v10.5 "Send table only" (write-table): the hub's block goes into ChemStation's
table exactly as a go would write it (the go run and the runs after it up to and
including the next QC), read back, and nothing starts: no RunSequence, no block in
hand. Then either a person presses Run at the PC and the hub follows it as its own
(adopted while the hub's sequence still shows paused, with no pause drain until a
heartbeat shows it running), or the hub's Resume sends the normal go, which finds the
table as the agent last wrote it and writes + starts it as today. Someone's table is
never written over (the refusal carries what it holds, for "Empty ChemStation's
table"), and a write that stopped part-way leaves nothing a person could run."""
from __future__ import annotations

import json

import pytest

from seqkit import QC, S1, S2, TableKit, go, hold
from gc_agent.chemstation import seqrunner

REV = "rev1"


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7, state="paused", rev=REV)
    k.hub.cs_next_default = (200, hold("paused"))
    k.step()                                       # the log read, the runner recovered
    return k


def _sent(first=S1, table=(S2, QC), rev=REV, **kw):
    body = dict(go(first, list(table)), rev=rev, write_only=True)
    body.update(kw)
    return body


def _write(kit, rid="csr_w1", seq=7, rev=REV, answer=None, args=None):
    if answer is not None:
        kit.hub.cs_table_script = [answer]
    out = kit.runner.handle_request({"id": rid, "op": "write-table", "issued_by": "Ryan",
                                     "args": args if args is not None
                                     else {"seq_id": seq, "rev": rev}})
    kit.outbox.deliver(kit.client)
    return out


def _final(kit, rid="csr_w1"):
    got = [b for r, b in kit.hub.cs_control_reports if r == rid and b["state"] != "accepted"]
    return got[-1] if got else None


def _meta(kit):
    raw = kit.ledger.get_kv(seqrunner.KV_LAST_META)
    return json.loads(raw) if raw else None


def _writes(kit):
    return [t for t in kit.cs.typed if t.startswith(("DelTabRow", "InsTabRow", "SetTab"))]


# ── writing the table, nothing started ──────────────────────────────────────
def test_write_table_writes_the_block_reads_it_back_and_starts_nothing(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1183", "26-1184", "AF26"]
    assert [r.get("DataFile", r.get("DataFilename")) for r in kit.cs.table] == \
        ["GC2_R000003", "GC2_R000004", "GC2_R000002"]
    assert kit.typed("RunSequence") == [] and kit.cs.seq_on == 0
    assert kit.runner.t is None and kit.runner.busy() is False
    f = _final(kit)
    assert f["state"] == "done" and f["result"] == {"rows": 3}
    assert "nothing was started" in f["detail"]
    accepted = [b for r, b in kit.hub.cs_control_reports if r == "csr_w1"
                and b["state"] == "accepted" and "progress" not in b]
    assert accepted, "accepted before anything was typed"
    assert kit.hub.cs_table_calls and kit.hub.cs_table_calls[0][0] == 7
    meta = _meta(kit)
    assert meta["seq"] == 7 and meta["sent_only"] is True and meta["rev"] == REV
    assert [r["id"] for r in meta["rows"]] == [3, 4, 2]
    assert kit.runner._is_last() is True
    assert kit.reports() == []                     # no run report: nothing ran
    kit.step(30)
    assert kit.typed("RunSequence") == [] and len(kit.cs.table) == 3   # left for the person


def test_the_block_is_cut_at_the_next_qc_and_a_qc_go_runs_alone(kit):
    assert _write(kit, answer=(200, _sent(S1, [S2, QC, dict(S1, id=9, data_file="GC2_R000009")])))\
        == "done"
    assert len(kit.cs.table) == 3 and _final(kit)["result"] == {"rows": 3}
    assert _write(kit, rid="csr_w2", answer=(200, _sent(QC, [S1]))) == "done"
    assert [r["SampleName"] for r in kit.cs.table] == ["AF26"]
    assert _final(kit, "csr_w2")["result"] == {"rows": 1}


def test_nothing_pending_on_the_hub_is_refused_and_nothing_is_typed(kit):
    assert _write(kit) == "refused"                    # the fake hub's default: 409 not-sent
    f = _final(kit)
    assert f["error"] == seqrunner.WRITE_NOT_SENT and "result" not in f
    assert kit.cs.typed == []


@pytest.mark.parametrize("answer", [
    (200, dict(go(S1, [S2, QC]), rev=REV)),                     # no write_only: not this route's
    (200, _sent(S1, [S1])),                                     # a repeated run: a bad table
    (200, dict(_sent(), decision="hold", run=None)),
    (409, {"error": "the sequence isn't paused", "reason": "not-paused"}),
    (200, b"<html>not json</html>"),
])
def test_a_bad_or_refused_answer_writes_nothing(kit, answer):
    assert _write(kit, answer=answer) == "refused"
    assert kit.cs.typed == [] and _meta(kit) is None


def test_a_hub_that_does_not_answer_writes_nothing(kit):
    assert _write(kit, answer=(502, b"<html>502 Bad Gateway</html>")) == "failed"
    assert "didn't answer" in _final(kit)["error"] and kit.cs.typed == []


def test_runs_edited_since_it_was_asked_for_are_refused(kit):
    assert _write(kit, answer=(200, _sent(rev="rev2"))) == "refused"
    assert _final(kit)["error"] == seqrunner.WRITE_CHANGED and kit.cs.typed == []


@pytest.mark.parametrize("args", [{}, {"seq_id": 7}, {"seq_id": "7", "rev": REV},
                                  {"seq_id": True, "rev": REV}, {"seq_id": 7, "rev": ""},
                                  {"seq_id": 7, "rev": REV, "x": 1}, None])
def test_bad_arguments_are_refused(kit, args):
    req = {"id": "csr_w1", "op": "write-table", "args": args}
    assert kit.runner.handle_request(req) == "refused"
    kit.outbox.deliver(kit.client)
    assert kit.hub.cs_table_calls == [] and kit.cs.typed == []


def test_another_sequence_than_the_hubs_active_one_is_refused(kit):
    assert _write(kit, seq=8, answer=(200, _sent())) == "refused"
    assert "not 8" in _final(kit)["error"] and kit.hub.cs_table_calls == []


def test_consent_off_refuses_before_asking_the_hub(kit):
    kit.consent = False
    assert _write(kit, answer=(200, _sent())) == "refused"
    assert kit.hub.cs_table_calls == [] and kit.cs.typed == []


def test_a_phase0_step_in_hand_refuses(kit):
    kit.runner.others_busy_fn = lambda: True
    assert _write(kit, answer=(200, _sent())) == "refused"
    assert _final(kit)["error"] == seqrunner.WRITE_PHASE0 and kit.cs.typed == []


def test_another_instrument_name_refuses(kit):
    other = dict(S1, instrument_name="GC-1")
    assert _write(kit, answer=(200, _sent(other))) == "refused"
    assert "instrument" in _final(kit)["error"] and kit.cs.typed == []


def test_a_block_in_hand_refuses_and_never_asks(kit):
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, [S2, QC]), rev=REV), 0)]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    calls = len(kit.hub.cs_table_calls)
    typed = list(kit.cs.typed)
    assert _write(kit, rid="csr_w9", answer=(200, _sent())) == "refused"
    assert _final(kit, "csr_w9")["error"] == seqrunner.WRITE_BUSY
    assert len(kit.hub.cs_table_calls) == calls and kit.cs.typed == typed


def test_a_sequence_running_at_the_pc_refuses(kit):
    kit.cs.table.append({"Vial": 5, "SampleName": "x", "Method": "D2887", "Inj": 1,
                         "SampleType": 1, "DataFile": "", "Comment": ""})
    kit.cs.run_sequence()
    kit.step()
    assert _write(kit, answer=(200, _sent())) == "refused"
    assert _writes(kit) == [] and kit.typed("RunSequence") == []


def test_someones_table_is_refused_with_what_it_holds(kit):
    theirs = [{"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "DataFile": "L1"},
              {"Vial": 2, "SampleName": "AF26", "Method": "SIMDISTB", "DataFile": "L2"},
              {"Vial": 3, "SampleName": "42100", "Method": "SIMDISTB", "DataFile": "L3"},
              {"Vial": 4, "SampleName": "42101", "Method": "SIMDISTB", "DataFile": "L4"}]
    kit.cs.table = [dict(r) for r in theirs]
    assert _write(kit, answer=(200, _sent())) == "refused"
    f = _final(kit)
    assert f["error"] == seqrunner.SOMEONES
    assert f["result"] == {"table": {"count": 4, "first": ["Blank", "AF26", "42100"],
                                     "seq_on": False}}
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "AF26", "42100", "42101"]
    assert _writes(kit) == [] and _meta(kit) is None


def test_a_write_that_reads_back_wrong_leaves_nothing_a_person_could_run(kit):
    real = kit.cs.execute

    def execute(text):                      # ChemStation takes a different name than sent
        real(text.replace('"AF26"', '"AF2"'))
    kit.cs.execute = execute
    assert _write(kit, answer=(200, _sent())) == "failed"
    f = _final(kit)
    assert "row 3" in f["error"] and "SampleName" in f["error"]
    assert kit.cs.table == []                         # emptied: nothing half-sent left
    assert _meta(kit) is None                         # never adopted if Run is pressed
    assert kit.typed("RunSequence") == []


def test_a_write_that_cannot_be_emptied_is_left_pending(kit):
    real = kit.cs.execute

    def execute(text):
        real(text.replace('"AF26"', '"AF2"'))
    kit.cs.execute = execute
    kit.pc.windows.open("Sequence Table: D7096")     # a window open: never DelTabRow under it
    out = _write(kit, answer=(200, _sent()))
    assert out in ("failed", "refused")
    if out == "failed":                               # written, then left for later
        assert kit.runner._pending() is not None and _meta(kit) is None
    assert kit.typed("RunSequence") == []


# ── Run pressed at the PC: the hub follows it as its own ────────────────────
def _sent_and_run_at_the_pc(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.step()
    kit.cs.run_sequence()                             # the person presses Run at the PC
    assert kit.run_until(lambda: kit.runner.t is not None, limit=20)


def test_run_at_the_pc_is_adopted_while_the_hub_still_shows_paused(kit):
    _sent_and_run_at_the_pc(kit)
    t = kit.runner.t
    assert t["sent_only"] is True and t["seq"] == 7 and t["rev"] == REV
    assert [r["id"] for r in t["rows"]] == [3, 4, 2]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []
    assert _meta(kit).get("sent_only") is None       # adopted once
    kit.runner.set_sequence(7, state="running", rev=REV)   # the hub flipped on that report
    kit.step()
    assert kit.runner.t["sent_only"] is False
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.runner.t is None)
    assert [s for r, s in kit.reports() if r == 3] == ["running", "ended"]
    assert (4, "ended") in kit.reports() and len(kit.cs.injections) == 3
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []
    assert kit.typed("RunSequence") == []             # the agent never started it
    assert not any(s == "refused" for _r, s in kit.reports())
    kit.step(3)
    assert kit.cs.table == []                         # B2: the finished block leaves the table


def test_a_hub_still_paused_never_drains_the_sent_block(kit):
    _sent_and_run_at_the_pc(kit)
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.runner.t is None)
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []
    assert len(kit.cs.injections) == 3


def test_once_the_hub_shows_running_its_pause_is_acted_on_again(kit):
    _sent_and_run_at_the_pc(kit)
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.step()
    kit.runner.set_sequence(7, state="paused", rev=REV)  # the hub's own pause, later
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"] and kit.typed("StopMethod") == []
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"])
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert len(kit.cs.injections) == 1


@pytest.mark.parametrize("gone", ["cancelled", "other"])
def test_a_cancelled_or_inactive_sequence_still_stops_after_the_run_in_progress(kit, gone):
    _sent_and_run_at_the_pc(kit)
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    if gone == "cancelled":
        kit.runner.set_sequence(None)
    else:
        kit.runner.set_sequence(8, state="running")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"])
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert len(kit.cs.injections) == 1


def test_a_table_edited_at_the_pc_still_stops_the_sent_block(kit):
    _sent_and_run_at_the_pc(kit)
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.t["edited"] = True                    # the log's edit collision (review fix 10)
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]


def test_runs_edited_after_sending_are_never_adopted(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.runner.set_sequence(7, state="paused", rev="rev2")   # removed/reordered since
    kit.cs.run_sequence()
    kit.step(10)
    assert kit.runner.t is None and kit.reports() == []
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []


def test_an_edit_after_adoption_waits_for_row0_then_drains(kit):
    """v10.4.3's guard holds for a sent block too: no StopMethod before row 0."""
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.step()
    kit.cs.run_sequence()
    # Adopt during PRERUN (before row 0 injects) via seq_table curr_data_file
    assert kit.run_until(lambda: kit.rules.state.sequence_on == 1, limit=20)
    kit.runner.step(kit.rules.state, [], seq_table={"curr_data_file": "GC2_R000003"})
    assert kit.runner.t is not None and kit.runner.t["injected"] == 0
    kit.runner.set_sequence(7, state="paused", rev="rev2")
    kit.step()
    assert kit.runner.t.get("reload_block") is True and kit.typed("StopMethod") == []
    assert kit.run_until(lambda: (3, "running") in kit.reports(), limit=2000)
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"] and kit.typed("StopMethod") == []
    assert kit.run_until(lambda: (3, "ended") in kit.reports(), limit=2000)
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"])


def test_a_hub_block_is_still_never_adopted_while_paused(kit):
    """Only a sent table: a normal block's meta (no sent_only) is never adopted paused."""
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, [S2, QC]), rev=REV), 0)]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.ledger.set_kv(seqrunner.KV, "")
    r = kit.make_runner()
    r.set_sequence(7, state="paused", rev=REV)
    r.step(kit.rules.state, [], seq_table={"curr_data_file": "GC2_R000003"})
    assert r.t is None


def test_an_unrelated_pc_sequence_is_never_adopted(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.cs.table = [{"Vial": 9, "SampleName": "theirs", "Method": "D2887", "Inj": 1,
                     "SampleType": 1, "DataFile": "039F3901", "Comment": ""}]
    kit.cs.run_sequence()
    kit.step(10)
    assert kit.runner.t is None and kit.reports() == []


# ── the hub's Resume after a sent table ─────────────────────────────────────
def test_resume_after_a_sent_table_rewrites_and_starts_it(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.step(3)
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, [S2, QC]), rev=REV), 0)]
    kit.step(2)
    assert kit.typed("RunSequence") == ["RunSequence"]
    assert kit.reports()[0] == (3, "started")
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1183", "26-1184", "AF26"]
    assert _meta(kit).get("sent_only") is None        # a normal block now
    assert kit.runner.t is not None and not kit.runner.t.get("sent_only")
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    assert not any(s == "refused" for _r, s in kit.reports())
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []


def test_resume_after_a_sent_table_with_an_edit_writes_the_new_block(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.runner.set_sequence(7, state="running", rev="rev2")
    kit.hub.cs_next_script = [(200, dict(go(S2, [QC]), rev="rev2"), 0)]
    kit.step(2)
    assert kit.typed("RunSequence") == ["RunSequence"]
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1184", "AF26"]
    assert kit.runner.t["rev"] == "rev2"


def test_resume_never_stops_before_row0_when_rev_flips_at_start(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, [S2, QC]), rev=REV), 0)]
    kit.step(2)
    assert kit.runner.t is not None and kit.runner.t["injected"] == 0
    kit.runner.set_sequence(7, state="running", rev="rev2")
    kit.step(3)
    assert kit.typed("StopMethod") == []
    assert kit.run_until(lambda: (3, "running") in kit.reports(), limit=2000)


def test_a_sent_table_someone_edited_at_the_pc_is_refused_on_resume(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.cs.table[0]["SampleName"] = "theirs"
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, [S2, QC]), rev=REV), 0)]
    kit.step(2)
    got = [b for r, b in kit.hub.cs_run_reports if b["state"] == "refused"]
    assert got and got[0]["error"] == seqrunner.SOMEONES and kit.typed("RunSequence") == []


def test_an_agent_restart_after_sending_still_adopts_a_run_at_the_pc(kit):
    assert _write(kit, answer=(200, _sent())) == "done"
    kit.runner = kit.make_runner()
    kit.runner.set_sequence(7, state="paused", rev=REV)
    kit.step()
    kit.cs.run_sequence()
    assert kit.run_until(lambda: kit.runner.t is not None, limit=20)
    assert kit.runner.t["sent_only"] is True
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []


# ── through the log bridge ───────────────────────────────────────────────────
def test_write_table_reaches_the_runner_through_the_bridge(tmp_path, hub, clock):
    from test_cs_v95_wiring import Parts, _bridge, _steps
    parts = Parts(tmp_path, clock)
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.set_sequence(7, "paused", rev=REV)
    hub.cs_next_default = (200, hold("paused"))
    _steps(lb, parts, n=2)
    assert lb.runner.others_busy_fn == lb.phase0.busy
    hub.cs_table_script = [(200, _sent())]
    lb.submit({"id": "csr_w1", "op": "write-table", "args": {"seq_id": 7, "rev": REV},
               "issued_by": "Ryan"})
    _steps(lb, parts, n=2)
    final = [b for r, b in hub.cs_control_reports if r == "csr_w1" and b["state"] != "accepted"]
    assert final and final[-1]["state"] == "done" and final[-1]["result"] == {"rows": 3}
    assert [r["SampleName"] for r in parts.cs.table] == ["26-1183", "26-1184", "AF26"]
    assert "RunSequence" not in parts.cs.typed
    assert lb.busy() is False and lb.runner.t is None
    # the phase-0 table ops still see no block: "Empty ChemStation's table" stays offered
    assert lb.phase0.table_busy_fn() is False


def test_the_dde_executor_still_refuses_write_table():
    from gc_agent.chemstation import executor
    assert "write-table" not in executor.OPS


# ── v10.5: clean self-update between blocks + delayed NOTREADY start ─────────

def test_clean_self_update_between_blocks_resumes_without_pausing(kit):
    """A planned self-update between blocks (mark_clean_update_restart with no block in
    flight) makes the newly booted runner send restarted=False so the hub continues the
    sequence automatically instead of pausing."""
    kit.runner.set_sequence(7, state="running", rev=REV)
    assert kit.runner.t is None
    kit.runner.mark_clean_update_restart()
    assert kit.ledger.get_kv(seqrunner.KV_CLEAN_UPDATE)
    # Simulate process restart on the same ledger
    r2 = kit.make_runner()
    r2.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, hold("paused"), 0)]
    r2.step(kit.rules.state, [])
    assert r2.restarted is False
    assert kit.ledger.get_kv(seqrunner.KV_CLEAN_UPDATE) == ""
    assert kit.hub.cs_next_calls and kit.hub.cs_next_calls[-1][1]["restarted"] is False


def test_unplanned_restart_between_blocks_still_reports_restarted_true(kit):
    """Without mark_clean_update_restart (crash / reboot), restarted stays True."""
    r2 = kit.make_runner()
    r2.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, hold("paused"), 0)]
    r2.step(kit.rules.state, [])
    assert kit.hub.cs_next_calls and kit.hub.cs_next_calls[-1][1]["restarted"] is True


def test_updater_waits_for_clear_finished_io_before_restarting(kit):
    """runner.busy() stays True while _clear_finished runs DelTabRow -1 so core._try_update
    cannot kill the agent 50 ms after DelTabRow is sent (the GC-1 12:18:56 race)."""
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, []), rev=REV), 0)]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    seen_busy = []
    real_clear = kit.runner._clear_finished

    def spy_clear(st):
        seen_busy.append((kit.runner.t is None, kit.runner.busy()))
        return real_clear(st)

    kit.runner._clear_finished = spy_clear
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.run_until(lambda: len(seen_busy) == 1)
    assert seen_busy == [(True, True)]           # self.t is None, yet busy() is still True!
    assert kit.runner.busy() is False            # clear finished -> now safe to update


def test_delayed_start_in_notready_does_not_fail_before_busy_timeout(kit):
    """When ChemStation is in NOTREADY/PRERUN (oven cooling/preparing), waiting past
    START_WAIT_S (180 s) must NOT falsely fail row 0 as 'did not start'."""
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [(200, dict(go(S1, []), rev=REV), 0)]
    # Suppress FakeChemStation auto-starting sequence_on so we simulate a slow oven cooldown
    orig_exec = kit.cs.execute
    kit.cs.execute = lambda text: None if text.strip() == "RunSequence" else orig_exec(text)
    kit.step()
    assert kit.runner.t is not None and kit.runner.t["seq_seen"] is False
    kit.rules.state.acq_status = "NOTREADY"
    kit.clock.advance(seqrunner.START_WAIT_S + 60)   # 240 s > 180 s, still < 600 s busy wait
    kit.runner.step(kit.rules.state, [])
    assert kit.runner.t is not None                  # NOT failed yet!
    assert not any(s == "failed" for _r, s in kit.reports())
    kit.clock.advance(seqrunner.START_WAIT_BUSY_S)   # past 600 s -> now fails cleanly
    kit.runner.step(kit.rules.state, [])
    kit.outbox.deliver(kit.client)
    assert kit.runner.t is None
    assert (3, "failed") in kit.reports()


def test_post_block_teardown_holds_next_ask_until_cp_finishes(kit):
    """GC-1 12:44:58 regression: when log says sequence_on=0 a few seconds before
    ChemStation's CP finishes teardown (_SequenceOn still 1), _clear_finished defers,
    _maybe_ask waits briefly instead of grabbing the next go and slamming into CP busy,
    and as soon as _retry_clear clears the table 5 s later the next block starts cleanly."""
    kit.runner.set_sequence(7, state="running", rev=REV)
    kit.hub.cs_next_script = [
        (200, dict(go(S1, []), rev=REV), 0),
        (200, dict(go(S2, []), rev=REV), 0),
    ]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    # Simulate CP still reporting _SequenceOn=1 for 6 s after log says sequence off
    teardown_done_at = [None]
    real_ask = kit.cl.ask

    def spy_ask(cmds):
        ans = real_ask(cmds)
        if any("_SequenceOn" in c.text for c in cmds) and kit.cs.seq_on == 0:
            if teardown_done_at[0] is None:
                teardown_done_at[0] = kit.clock() + 6.0
            if kit.clock() < teardown_done_at[0]:
                return ["1" if "_SequenceOn" in c.text else v for c, v in zip(cmds, ans)]
        return ans

    kit.cl.ask = spy_ask
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.runner.t is None and kit.runner._pending() is not None)
    # 1 s after block end: teardown still in flight -> must NOT ask /next or refuse run 4!
    kit.clock.advance(1.0)
    kit.step()
    assert not any(r == 4 and s == "refused" for r, s in kit.reports())
    # After teardown finishes (> 6 s), _retry_clear succeeds and run 4 starts cleanly
    assert kit.run_until(lambda: (4, "running") in kit.reports())
    assert not any(s == "refused" for _r, s in kit.reports())
