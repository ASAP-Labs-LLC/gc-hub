"""v9.5.2: an abort never lands in the autosampler's after-injection steps.

Ryan, GC-2's step 4: "it didn't return the vial on the abort". RUN at 16:48:53.094,
the agent's StopMethod 25 ms later, ChemStation's "in StopRun" about 2 s after the
injection, while the autosampler was still washing and returning the vial: the vial
stayed in the injector turret. ChemStation's log has no clear "autosampler idle" line
(a normal injection logs no injector activity after RUN; NEWVIAL appears only when a
sequence loads and after the abort), so StopMethod waits ``abort_wait_s`` (per GC,
default 60 s) after the injection: the hub's Abort and phase 0's abort-test alike. An
abort asked for sooner is queued and says so; later in a run, between runs or before
an injection it stops at once, as before. Run on the fake clock."""
from __future__ import annotations

from datetime import datetime

from gc_agent.chemstation import phase0, seqrunner
from seqkit import BLANK, QC, TableKit, go
from test_cs_phase0 import Kit


def _inj(kit):
    return datetime.fromisoformat(kit.runner.t["last_inj"]).timestamp()


def _abort(kit):
    return kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                      "issued_by": "Ryan"})


def _said(kit, rid="csr_1"):
    return [b.get("progress") for r, b in kit.hub.cs_control_reports
            if r == rid and b["state"] == "accepted" and b.get("progress")]


def test_the_default_wait_is_a_minute():
    assert seqrunner.ALS_WAIT_S == 60.0 and phase0.ALS_WAIT_S == 60.0


def test_an_abort_seconds_after_the_injection_waits_for_the_autosampler(tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    inj = _inj(kit)
    assert clock() - inj < 20
    assert _abort(kit) == "queued"
    while clock() < inj + 58:
        kit.step(dt=2.0)
        assert kit.typed("StopMethod") == []                 # never inside the wait
    assert any(s.startswith("Stopping once the autosampler has put vial 1 back (")
               and s.endswith(" left)") for s in _said(kit)), _said(kit)
    assert kit.run_until(lambda: kit.typed("StopMethod"), dt=1.0, limit=10)
    assert clock() >= inj + seqrunner.ALS_WAIT_S
    assert kit.run_until(lambda: any(r == "csr_1" and b["state"] == "done"
                                     for r, b in kit.hub.cs_control_reports))
    assert (1, "failed") in kit.reports()


def test_later_in_the_run_it_stops_at_once(tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    while clock() < _inj(kit) + seqrunner.ALS_WAIT_S + 5:
        kit.step(dt=5.0)
    assert _abort(kit) == "sent" and kit.typed("StopMethod") == ["StopMethod"]


def test_the_wait_is_the_gcs_setting(tmp_path, hub, clock):
    kit = TableKit(tmp_path, hub, clock)
    kit.runner.abort_wait_s = 20.0
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    inj = _inj(kit)
    _abort(kit)
    assert kit.run_until(lambda: kit.typed("StopMethod"), dt=1.0, limit=60)
    assert inj + 20 <= clock() < inj + 30


def test_phase_0s_abort_test_waits_too_and_still_aborts_during_the_blank(tmp_path, hub, clock,
                                                                        monkeypatch):
    from gc_agent.chemstation import progress
    monkeypatch.setattr(progress, "MIN_S", 0.0)           # every word posted (no real time)
    monkeypatch.setattr(progress, "CLOSE_WAIT_S", 2.0)
    kit = Kit(tmp_path, hub, clock)
    kit.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    assert kit.req("abort-test", rid="csr_3", qc_name="AF26") == "sent"
    inj = None
    for _ in range(2000):
        kit.step(dt=1.0)
        if inj is None and kit.cs.injections:
            inj = clock()
        if inj is not None and "StopMethod" not in kit.cs.typed:
            assert clock() < inj + phase0.ALS_WAIT_S + 2
        if "StopMethod" in kit.cs.typed:
            break
    assert inj is not None and clock() >= inj + phase0.ALS_WAIT_S - 1
    said = [b.get("progress") for r, b in kit.hub.cs_control_reports
            if r == "csr_3" and b.get("progress")]
    assert any(s and s.startswith("Stopping once the autosampler has put the blank (vial 1) back") for s in said), said[-6:]
    for _ in range(1000):
        kit.step(dt=5.0)
        f = kit.final("csr_3")
        if f and f["state"] in ("done", "failed", "refused"):
            break
    assert kit.final("csr_3")["state"] == "done"
    assert [v for _r, v, _f in kit.cs.injections] == [1]          # vial 2 never ran
