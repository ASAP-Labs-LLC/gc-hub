"""alerts_text (master plan §3.7, spec §12): every event's words, and no Lab
ID or customer name ever reaches a title or body."""
from __future__ import annotations

import re

import pytest

import alerts_text
from alerts_text import compose


def test_events_and_priorities():
    assert alerts_text.EVENTS == {
        "qc-failed": "urgent", "sequence-paused": "urgent", "qc-late": "urgent",
        "qc-no-limits": "urgent", "agent-offline": "urgent", "pc-used": "high",
        "agent-restarted": "high", "sequence-started": "default", "run-starting": "default",
        "sequence-progress": "default", "sequence-heartbeat": "default",
        "sequence-finished": "default", "qc-only-ended": "default", "offline-runs": "default",
        "vetting-on": "high", "vetting-off": "default",
        "gc-stuck": "urgent", "gc-error": "urgent", "cs-closed-unexpectedly": "urgent",
        "cs-crashed": "urgent", "cs-closed": "default",          # v9.1, from the log
        "run-aborted": "urgent",
        "test": "default"}


@pytest.mark.parametrize("event,facts,title,body", [
    ("qc-failed", {"instrument": "GC-2", "cut": "90%", "value": 329.1, "low": 331.48,
                   "high": 338.32, "vial": 13},
     "GC-2: QC failed, sequence held",
     "QC 90% read 329.1 (limits 331.5–338.3). Held before vial 13; nothing else injected. "
     "GC-2 is QC only."),
    ("qc-failed", {"instrument": "GC-2",
                   "cut": "ASTM D2887/D86 - Distillation in Petroleum Products, 90% Recovery",
                   "low": 331.48, "high": 338.32},
     "GC-2: QC failed, sequence held",
     "QC 90% had no value (limits 331.5–338.3). Held before the next vial; nothing else "
     "injected. GC-2 is QC only."),
    ("qc-failed", {"instrument": "GC-2", "value": 329.1},
     "GC-2: QC failed, sequence held",
     "A QC cut read 329.1, outside LEM's limits. Held before the next vial; nothing else "
     "injected. GC-2 is QC only."),
    ("qc-failed", {},
     "The GC: QC failed, sequence held",
     "A QC cut was outside LEM's limits. Held before the next vial; nothing else injected. "
     "The GC is QC only."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "stuck", "state": "NOTREADY",
                         "minutes": 12, "vial": 14},
     "GC-2: sequence paused", "Stuck in NOTREADY for 12 min at vial 14."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "stuck"},
     "GC-2: sequence paused", "Stuck."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "error", "state": "ERROR",
                         "vial": 3},
     "GC-2: sequence paused", "ChemStation showed ERROR at vial 3."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "error"},
     "GC-2: sequence paused", "ChemStation showed an error."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "no-injection", "vial": 7},
     "GC-2: sequence paused", "Vial 7 did not inject."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "refused", "vial": 7},
     "GC-2: sequence paused", "The GC PC refused to start vial 7."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "table-occupied", "vial": 1},
     "GC-2: sequence paused",
     "ChemStation still holds an older sequence table; empty it on the run page to start vial 1."),
    ("run-starting", {"instrument": "GC-1", "vial": 1, "runs": 7, "finish": "14:38"},
     "GC-1: run starting", "Vial 1 is starting (7 runs, done ~14:38)."),
    ("run-starting", {"instrument": "GC-2", "vial": 53},
     "GC-2: run starting", "Vial 53 is starting."),
    ("run-starting", {},
     "The GC: run starting", "Starting on ChemStation."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "failed", "vial": 7},
     "GC-2: sequence paused", "Vial 7 did not start."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "unknown", "vial": 7},
     "GC-2: sequence paused", "The GC PC lost track of vial 7; check it before resuming."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "external-run"},
     "GC-2: sequence paused", "A run was started at the PC."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "restarted"},
     "GC-2: sequence paused", "The agent on the GC PC restarted mid-sequence."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "agent-offline"},
     "GC-2: sequence paused", "The GC PC stopped answering."),
    ("sequence-paused", {"instrument": "GC-2", "person": "Ryan"},
     "GC-2: sequence paused", "Paused by Ryan."),
    ("sequence-paused", {"instrument": "GC-2"},
     "GC-2: sequence paused", "A person needs to look at it."),
    ("qc-late", {"instrument": "GC-2", "minutes": 20},
     "GC-2: no QC result after 20 min",
     "The next vial waits for the QC verdict. Re-run the QC or treat it as failed on the run "
     "page."),
    ("qc-late", {"instrument": "GC-2"},
     "GC-2: QC result is late",
     "The next vial waits for the QC verdict. Re-run the QC or treat it as failed on the run "
     "page."),
    ("qc-no-limits", {"instrument": "GC-2"},
     "GC-2: can't judge QC, LEM's limits are unavailable",
     "The next vial waits. The QC is judged again when LEM's limits are back."),
    ("agent-offline", {"instrument": "GC-2", "minutes": 2},
     "GC-2: the GC PC stopped answering",
     "No word from the GC PC for 2 min while a sequence is active. It starts nothing until it "
     "is back."),
    ("agent-offline", {"instrument": "GC-2", "minutes": 2, "vial": 14},
     "GC-2: the GC PC stopped answering",
     "No word from the GC PC for 2 min while a sequence is active. It may run on its own up to "
     "vial 14, then waits."),
    ("offline-runs", {"instrument": "GC-2", "runs": 6},
     "GC-2: ran on its own while the hub was unreachable",
     "GC-2 ran 6 runs while the hub was unreachable. The results are on the run page."),
    ("offline-runs", {"instrument": "GC-2", "runs": 1},
     "GC-2: ran on its own while the hub was unreachable",
     "GC-2 ran 1 run while the hub was unreachable. The results are on the run page."),
    ("offline-runs", {},
     "The GC: ran on its own while the hub was unreachable",
     "The GC ran on its own while the hub was unreachable. The results are on the run page."),
    ("pc-used", {"instrument": "GC-2", "state": "PRERUN"},
     "GC-2: sequence paused, a run was started at the PC",
     "ChemStation went to PRERUN with no run from the hub. Resume on the run page when the PC "
     "is free."),
    ("pc-used", {"instrument": "GC-2"},
     "GC-2: sequence paused, a run was started at the PC",
     "Someone started a run at the GC PC. Resume on the run page when the PC is free."),
    ("agent-restarted", {"instrument": "GC-2", "vial": 14},
     "GC-2: sequence paused, the agent restarted",
     "The GC PC lost track of vial 14; check it before resuming."),
    ("agent-restarted", {"instrument": "GC-2"},
     "GC-2: sequence paused, the agent restarted",
     "The agent on the GC PC restarted mid-sequence. Resume on the run page."),
    ("sequence-started", {"instrument": "GC-2", "runs": 40, "finish": "17:20",
                          "person": "Ryan"},
     "GC-2: sequence started", "40 runs, done ~17:20. Started by Ryan."),
    ("sequence-started", {"instrument": "GC-2", "runs": 1},
     "GC-2: sequence started", "1 run."),
    ("sequence-started", {"instrument": "GC-2", "finish": "09:05"},
     "GC-2: sequence started", "Done ~09:05."),
    ("sequence-started", {"instrument": "GC-2"}, "GC-2: sequence started", "Started."),
    ("sequence-progress", {"instrument": "GC-2", "percent": 25, "done": 10, "total": 40,
                           "finish": "17:20"},
     "GC-2: 25% done (10/40)",
     "GC-2 is off to a great start — cruising right along, done ~17:20."),
    ("sequence-progress", {"instrument": "GC-2", "percent": 50, "done": 20, "total": 40,
                           "finish": "17:20"},
     "GC-2: halfway there (20/40)",
     "GC-2 hit the halfway mark and everything looks good, done ~17:20."),
    ("sequence-progress", {"instrument": "GC-2", "percent": 75, "done": 30, "total": 40,
                           "finish": "17:20"},
     "GC-2: 75% done (30/40)",
     "GC-2 is on the home stretch, done ~17:20!"),
    ("sequence-progress", {"instrument": "GC-2", "percent": 50},
     "GC-2: halfway there",
     "GC-2 hit the halfway mark and everything looks good."),
    ("sequence-progress", {},
     "The GC: progress update",
     "The GC is moving right along."),
    ("sequence-heartbeat", {"instrument": "GC-2", "done": 30, "total": 100, "finish": "18:40"},
     "GC-2: running smoothly (30/100)",
     "GC-2 is happily chugging away (30/100), done ~18:40."),
    ("sequence-heartbeat", {"instrument": "GC-2", "done": 30, "total": 100},
     "GC-2: running smoothly (30/100)",
     "GC-2 is happily chugging away (30/100)."),
    ("sequence-heartbeat", {},
     "The GC: still running",
     "The GC is happily chugging away."),
    ("sequence-finished", {"instrument": "GC-2", "runs": 40},
     "GC-2: sequence finished, 40 runs",
     "Way to go! All 40 runs are in the books — nothing left to run."),
    ("sequence-finished", {"instrument": "GC-2", "runs": 1},
     "GC-2: sequence finished, 1 run",
     "Way to go! 1 run is in the books — nothing left to run."),
    ("sequence-finished", {"instrument": "GC-2"},
     "GC-2: sequence finished",
     "Way to go! Every run is settled and nothing is left to run."),
    ("qc-only-ended", {"instrument": "GC-2", "person": "Ryan"},
     "GC-2: QC only ended by Ryan", "Customer samples can run again."),
    ("qc-only-ended", {"instrument": "GC-2"},
     "GC-2: QC only ended", "Customer samples can run again."),
    # lane W (spec §23): LEM-down vetting
    ("vetting-on", {"instrument": "GC-2"},
     "GC-2: LEM isn't reading it", "New results wait for approval in the hub."),
    ("vetting-on", {"instrument": "GC-2", "reason_code": "lem-stopped"},
     "GC-2: LEM isn't reading it", "New results wait for approval in the hub."),
    ("vetting-on", {"instrument": "GC-2", "reason_code": "lem-missing"},
     "GC-2: LEM isn't reading it", "New results wait for approval in the hub."),
    ("vetting-on", {"instrument": "GC-2", "reason_code": "lem-unreachable"},
     "GC-2: LEM can't be reached", "New results wait for approval in the hub."),
    ("vetting-on", {"instrument": "GC-2", "person": "Ryan C"},
     "GC-2: results wait for approval",
     "Vetting turned on by Ryan C. New results wait for approval in the hub."),
    ("vetting-on", {}, "The GC: LEM isn't reading it", "New results wait for approval in the hub."),
    ("vetting-off", {"instrument": "GC-2"},
     "GC-2: LEM is reading it again", "New results go out as usual."),
    ("vetting-off", {"instrument": "GC-2", "person": "Ryan C", "runs": 0},
     "GC-2: vetting turned off by Ryan C", "New results go out as usual."),
    ("vetting-off", {"instrument": "GC-2", "person": "Ryan C", "runs": 1},
     "GC-2: vetting turned off by Ryan C",
     "New results go out as usual. 1 result still waits for approval."),
    ("vetting-off", {"instrument": "GC-2", "person": "Ryan C", "runs": 3},
     "GC-2: vetting turned off by Ryan C",
     "New results go out as usual. 3 results still wait for approval."),
    ("test", {"instrument": "GC-2", "person": "Ryan"},
     "GC-2: test alert", "Alerts from the GC hub reach this device. Sent by Ryan."),
    ("test", {}, "GC hub: test alert", "Alerts from the GC hub reach this device."),
    ("gc-stuck", {"instrument": "GC-2", "state": "PRERUN", "minutes": 10, "vial": 96},
     "GC-2: stuck in PRERUN",
     "ChemStation has been in PRERUN for over 10 min during its sequence, at vial 96. "
     "Check the GC."),
    ("gc-error", {"instrument": "GC-2"}, "GC-2: ChemStation shows an error",
     "ChemStation has been in ERROR for over a minute. Check the GC."),
    ("cs-closed-unexpectedly", {"instrument": "GC-2"}, "GC-2: ChemStation closed unexpectedly",
     "Nothing runs on GC-2 until someone opens ChemStation again."),
    ("run-aborted", {"instrument": "GC-2", "reason_code": "instrument-error-stopped", "vial": 37},
     "GC-2: a run was stopped by an instrument error",
     "Vial 37 was stopped by an instrument error. The sequence stopped. Check the GC."),
    ("cs-crashed", {"instrument": "GC-2"}, "GC-2: ChemStation crashed",
     "Windows recorded a ChemStation crash. Nothing runs on GC-2 until someone opens ChemStation "
     "again."),
    ("cs-closed", {}, "The GC: ChemStation was closed",
     "Nothing runs on The GC until someone opens ChemStation again."),
])
def test_compose(event, facts, title, body):
    assert compose(event, facts) == (title, body, alerts_text.EVENTS[event])


def test_every_event_has_a_case_above():
    covered = {"qc-failed", "sequence-paused", "qc-late", "qc-no-limits", "agent-offline",
               "pc-used", "agent-restarted", "sequence-started", "run-starting",
               "sequence-progress", "sequence-heartbeat", "sequence-finished",
               "qc-only-ended", "offline-runs", "vetting-on", "vetting-off", "test",
               "gc-stuck", "gc-error", "cs-closed-unexpectedly", "cs-closed", "cs-crashed",
               "run-aborted"}
    assert covered == set(alerts_text.EVENTS)


def test_unknown_event():
    with pytest.raises(ValueError):
        compose("lab-id-leak", {})


def test_facts_not_a_mapping():
    assert compose("qc-no-limits", None)[0] == "The GC: can't judge QC, LEM's limits are unavailable"


@pytest.mark.parametrize("cut,label", [
    ("IBP", "IBP"), ("FBP", "FBP"), ("5%", "5%"), ("95%", "95%"),
    ("ASTM D2887/D86 - Distillation in Petroleum Products, IBP", "IBP"),
    ("ASTM D2887/D86 - Distillation in Petroleum Products, 10% Recovery", "10%"),
    ("15%", None), ("100%", None), ("T90", None), ("26-1183", None), (90, None),
])
def test_cut_labels(cut, label):
    _, body, _ = compose("qc-failed", {"instrument": "GC-2", "cut": cut, "value": 1.0})
    assert body.startswith(f"QC {label} read" if label else "A QC cut read")


HOSTILE = {
    "lab_id": "26-1183", "customer": "Acme Fuels", "sample": "Acme Fuels 26-1183",
    "qc_name": "26-1183", "detail": "26-1183 for Acme Fuels", "name": "Acme Fuels",
    "instrument": "GC-2; 26-1183", "person": "Acme Fuels (26-1183)",
    "cut": "Acme Fuels 26-1183", "state": "Acme Fuels", "finish": "26-1183",
    "reason_code": "26-1183", "value": "26-1183", "low": "Acme", "high": "26-1183",
    "vial": "26-1183", "minutes": "1183 Acme", "runs": "26-1183",
    "done": "26-1183", "total": "Acme", "percent": "25% 26-1183",
}
LEAKS = ("26-1183", "1183", "Acme", "Fuels")


@pytest.mark.parametrize("event", sorted(alerts_text.EVENTS))
def test_hostile_facts_never_reach_the_text(event):
    title, body, priority = compose(event, HOSTILE)
    for leak in LEAKS:
        assert leak not in title, (event, title)
        assert leak not in body, (event, body)
    assert priority == alerts_text.EVENTS[event]


@pytest.mark.parametrize("event", sorted(alerts_text.EVENTS))
@pytest.mark.parametrize("reason", alerts_text.REASON_CODES)
def test_hostile_with_every_reason_code(event, reason):
    title, body, _ = compose(event, dict(HOSTILE, reason_code=reason))
    assert not any(leak in title + body for leak in LEAKS)


def test_hostile_instrument_and_person_are_replaced():
    title, body, _ = compose("qc-only-ended", HOSTILE)
    assert title == "The GC: QC only ended by someone"


def test_numbers_are_re_rendered():
    _, body, _ = compose("qc-failed", {"instrument": "GC-2", "cut": "90%", "value": 329.149,
                                       "low": 331, "high": 338.25, "vial": True})
    assert body.startswith("QC 90% read 329.1 (limits 331.0–338.2). Held before the next vial")
    _, body, _ = compose("qc-failed", {"value": float("nan"), "low": float("inf"), "high": 1})
    assert body.startswith("A QC cut was outside LEM's limits.")
    title, _, _ = compose("qc-late", {"minutes": 19.6})
    assert title == "The GC: no QC result after 20 min"
    _, body, _ = compose("sequence-paused", {"reason_code": "stuck", "vial": 151})
    assert body == "Stuck."


HUGE = [10 ** 400, -10 ** 400, 10 ** 300, 1e308, 1e6, 123456789.5, 10 ** 12]


@pytest.mark.parametrize("big", HUGE)
@pytest.mark.parametrize("event,key", [("qc-failed", "value"), ("qc-failed", "low"),
                                       ("qc-failed", "high"), ("qc-late", "minutes"),
                                       ("sequence-finished", "runs"),
                                       ("sequence-progress", "done"),
                                       ("sequence-progress", "total"),
                                       ("sequence-heartbeat", "done"),
                                       ("sequence-heartbeat", "total"),
                                       ("offline-runs", "runs"),
                                       ("sequence-paused", "minutes")])
def test_huge_numbers_never_raise_or_flood_the_text(event, key, big):
    facts = {"instrument": "GC-2", "cut": "90%", "value": 1, "low": 1, "high": 2,
             "done": 1, "total": 100, "percent": 50,
             "reason_code": "stuck", "state": "Run", "vial": 3, key: big}
    title, body, _ = compose(event, facts)
    assert len(title) < 140 and len(body) < 240
    assert not re.search(r"\d{8,}", title + " " + body)


def test_big_numbers_are_clamped_in_words():
    _, body, _ = compose("qc-failed", {"cut": "90%", "value": 10 ** 400, "low": 331, "high": 338})
    assert ">999999" in body
    _, body, _ = compose("qc-failed", {"cut": "90%", "value": -2e6, "low": 331, "high": 338})
    assert "<-999999" in body
    title, _, _ = compose("qc-late", {"minutes": 5_000_000})
    assert title == "The GC: no QC result after >999999 min"
    title, _, _ = compose("sequence-finished", {"runs": 10 ** 300})
    assert title.endswith(">999999 runs")
    _, body, _ = compose("qc-failed", {"cut": "90%", "value": 999999, "low": 1, "high": 2})
    assert "999999.0" in body
