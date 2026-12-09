"""v10.4: blank & QC drift tracking (drift.py), seq_table / als_info / cs_sequence.rev
and self-healing CDF auto-reconciliation (cs_status.py), manual reconcile & bulk skip_runs
with live table reload (sequences.py), and the 4 new routes (sequences_api.py)."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("netCDF4")
flask = pytest.importorskip("flask")

from lane_h_helpers import (  # noqa: E402
    METHOD,
    OK_BLOCK,
    cshub,
    make_sequence,
    set_admin_password,
    utcnow,
)

import cs_status  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402
import sequences  # noqa: E402
import sequences_api  # noqa: E402
import store  # noqa: E402
import web_auth  # noqa: E402

FMT = "%Y-%m-%dT%H:%M:%S"
INJECTED = datetime(2026, 9, 25, 14, 23, 0)
MACRO_BLOCK = dict(
    OK_BLOCK,
    service="log",
    macro="ok",
    macro_detail=None,
    macro_version="9.5.0",
    stage="Data capture",
    run_time_min=4.2,
    run_time_at="2026-12-08T10:00:00",
    polled_at="2026-12-08T10:00:05",
    expected_run_min=11.0,
    vial=3,
    seq_line=1,
)


def _utc(local_naive: datetime) -> str:
    return store._ts(local_naive.astimezone(timezone.utc))


def _expected_rev(db, seq_id: int) -> str:
    rows = cs_store.runs.list_for(seq_id, db=db)
    planned = sorted(
        (r for r in rows if r["state"] not in ("removed", "skipped")),
        key=lambda r: (r["position"], r["id"]),
    )
    sig = ",".join(f"{r['id']}:{r['position']}:{r['vial']}" for r in planned)
    return hashlib.sha1(sig.encode()).hexdigest()[:12]


# ── 1. drift.py ─────────────────────────────────────────────────────────────

def test_drift_module_never_imports_app():
    import drift

    assert "app" not in sys.modules or not hasattr(drift, "app")
    src = open(drift.__file__, encoding="utf-8").read()
    assert "import app" not in src


def test_drift_unknown_instrument_raises_not_found(cshub):
    import drift

    with pytest.raises(cs_status.NotFound):
        drift.instrument_drift("nope", db=cshub.db)


def test_drift_empty_instrument(cshub):
    import drift

    out = drift.instrument_drift("gc2", db=cshub.db)
    assert out == {"instrument_id": "gc2", "blanks": [], "qcs": []}


def test_drift_blanks_from_real_cdfs_settings_and_order(cshub):
    import drift

    # Submit 2 clean blanks and 1 dirty blank (diesel signal named "Blank"), plus a normal sample
    t1 = datetime(2026, 9, 25, 8, 0, 0)
    t2 = datetime(2026, 9, 25, 9, 0, 0)
    t3 = datetime(2026, 9, 25, 10, 0, 0)
    t4 = datetime(2026, 9, 25, 11, 0, 0)

    c1 = cshub.hub.cdf("blank", name="Blank", injected=t1)
    c2 = cshub.hub.cdf("diesel", name="Blank2", injected=t2)  # dirty blank (> 200 pA)
    c3 = cshub.hub.cdf("blank", name="Blank3", injected=t3)
    s_norm = cshub.hub.cdf("diesel", name="26-1183", injected=t4)

    r1 = cshub.hub.submit(c1, instrument="gc1", source_name="B1.CDF")
    r2 = cshub.hub.submit(c2, instrument="gc1", source_name="B2.CDF")
    r3 = cshub.hub.submit(c3, instrument="gc1", source_name="B3.CDF")
    cshub.hub.submit(s_norm, instrument="gc1", source_name="S1.CDF")
    cshub.hub.worker().run_until_idle()

    # Also add a non-final blank (received) that must be excluded
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            store.samples.insert_received(
                "gc1", "Blank4", "2026-09-25 12:00:00", "cdf",
                cdf_sha256="f" * 64, cdf_path="cdf/gc1/unprocessed.CDF",
                method_name=METHOD, is_blank=1, status="received", db=conn,
            )

    out = drift.instrument_drift("gc1", db=cshub.db)
    assert out["instrument_id"] == "gc1"
    blanks = out["blanks"]
    # Oldest -> newest, normal sample & non-final blank excluded
    assert [b["sample_id"] for b in blanks] == [r1.sample_id, r2.sample_id, r3.sample_id]
    assert [b["lab_id"] for b in blanks] == ["Blank", "Blank2", "Blank3"]
    assert blanks[0]["threshold_pa"] == 200.0
    assert blanks[0]["max_intensity_pa"] is not None and blanks[0]["ok"] is True
    assert blanks[1]["max_intensity_pa"] is not None and blanks[1]["max_intensity_pa"] > 200.0
    assert blanks[1]["ok"] is False
    assert blanks[2]["max_intensity_pa"] is not None and blanks[2]["ok"] is True

    # Respects blank_limit (keeps the newest N, returned oldest -> newest)
    limited = drift.instrument_drift("gc1", db=cshub.db, blank_limit=2)["blanks"]
    assert [b["sample_id"] for b in limited] == [r2.sample_id, r3.sample_id]

    # Respects settings.json blank_max_intensity_pa
    (cshub.data / "settings.json").write_text(
        json.dumps({"blank_max_intensity_pa": "1000000"}), encoding="utf-8"
    )
    permissive = drift.instrument_drift("gc1", db=cshub.db)["blanks"]
    assert all(b["threshold_pa"] == 1000000.0 and b["ok"] is True for b in permissive)


def test_drift_blanks_notes_and_missing_cdf_fallback(cshub):
    import drift

    s1 = cshub.final_sample("gc2", "Blank", "2026-12-01 08:00:00", is_blank=1)
    # Put max_intensity_pa in revision notes for s2
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            s2 = store.samples.insert_received(
                "gc2", "Blank2", "2026-12-01 09:00:00", "cdf",
                cdf_sha256="a" * 64, cdf_path="cdf/gc2/missing2.CDF",
                method_name=METHOD, is_blank=1, db=conn,
            )
            store.add_revision(
                conn, s2, {"Lab ID": "Blank2"}, reason="processed",
                notes={"max_intensity_pa": 145.6},
            )
            store.samples.set_status(s2, "final", db=conn)

    blanks = drift.instrument_drift("gc2", db=cshub.db)["blanks"]
    assert [b["sample_id"] for b in blanks] == [s1, s2]
    assert blanks[0]["max_intensity_pa"] is None and blanks[0]["ok"] is True
    assert blanks[1]["max_intensity_pa"] == 145.6 and blanks[1]["ok"] is True


def test_drift_qcs_signed_half_band_pct_and_filtering(cshub):
    import drift

    s1 = cshub.final_sample("gc2", "AF26", "2026-12-01 08:00:00")
    s2 = cshub.final_sample("gc2", "AF26", "2026-12-01 09:00:00")
    s3 = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00")
    s4 = cshub.final_sample("gc2", "AF26", "2026-12-01 11:00:00")
    now = store.now_iso()

    # Verdict 1 (pass): cut A at midpoint (0%), cut B at +50% -> worst_pct=+50.0
    v1 = cs_store.verdicts.add(
        sample_id=s1, revision=1, instrument_id="gc2", run_id=None, qc_name="AF26",
        injection_dt="2026-12-01 08:00:00", at=now, outcome="pass", reason="ok",
        cuts=[
            {"test": "IBP", "value": 100.0, "low": 90.0, "high": 110.0, "ok": True},
            {"test": "50% Recovery", "value": 205.0, "low": 190.0, "high": 210.0, "ok": True},
        ],
        limits={}, first=True, db=cshub.db,
    )
    # Verdict 2 (no-verdict): MUST be excluded!
    cs_store.verdicts.add(
        sample_id=s2, revision=1, instrument_id="gc2", run_id=None, qc_name="AF26",
        injection_dt="2026-12-01 09:00:00", at=now, outcome="no-verdict", reason="no limits",
        cuts=[], limits={}, first=True, db=cshub.db,
    )
    # Verdict 3 (fail): cut A at +40%, cut B below low (-125.0%), cut C has value=None, cut D half=0
    v3 = cs_store.verdicts.add(
        sample_id=s3, revision=1, instrument_id="gc2", run_id=None, qc_name="AF26",
        injection_dt="2026-12-01 10:00:00", at=now, outcome="fail", reason="low",
        cuts=[
            {"test": "10% Recovery", "value": 154.0, "low": 140.0, "high": 160.0, "ok": True},
            {"test": "90% Recovery", "value": 317.5, "low": 320.0, "high": 340.0, "ok": False},
            {"test": "FBP", "value": None, "low": 350.0, "high": 370.0, "ok": False},
            {"test": "ZeroBand", "value": 100.0, "low": 100.0, "high": 100.0, "ok": True},
        ],
        limits={}, first=True, db=cshub.db,
    )
    # Verdict 4 (pass, empty cuts -> worst_pct None, worst_test None)
    v4 = cs_store.verdicts.add(
        sample_id=s4, revision=1, instrument_id="gc2", run_id=None, qc_name="AF26",
        injection_dt="2026-12-01 11:00:00", at=now, outcome="pass", reason="ok",
        cuts=[], limits={}, first=True, db=cshub.db,
    )

    out = drift.instrument_drift("gc2", db=cshub.db)
    qcs = out["qcs"]
    assert [q["id"] for q in qcs] == [v1, v3, v4]
    assert qcs[0]["outcome"] == "pass"
    assert qcs[0]["worst_pct"] == 50.0
    assert qcs[0]["worst_test"] == "50% Recovery"
    assert qcs[0]["injection_dt"] == "2026-12-01 08:00:00"
    assert qcs[0]["at"] == now

    assert qcs[1]["outcome"] == "fail"
    assert qcs[1]["worst_pct"] == -125.0
    assert qcs[1]["worst_test"] == "90% Recovery"

    assert qcs[2]["outcome"] == "pass"
    assert qcs[2]["worst_pct"] is None
    assert qcs[2]["worst_test"] is None

    # qc_limit keeps newest N, returned oldest -> newest
    limited = drift.instrument_drift("gc2", db=cshub.db, qc_limit=2)["qcs"]
    assert [q["id"] for q in limited] == [v3, v4]


# ── 2. cs_status.py: seq_table, als_info, live forwarding, rev, link_sample ─

def test_clean_block_omits_new_keys_for_older_agents():
    b = cs_status.clean_block(OK_BLOCK)
    assert "seq_table" not in b
    assert "als_info" not in b


def test_clean_block_validates_seq_table_and_als_info():
    many_rows = [
        {"line": i, "vial": i, "name": f"Sample-{i}" + "x" * 90,
         "data_file": f"DF_{i}" + "y" * 90, "state": "waiting"}
        for i in range(1, 210)
    ]
    many_rows[0]["state"] = "ended"
    many_rows[1]["state"] = "running"
    many_rows.insert(2, {"line": 99, "vial": 5, "name": "Bad", "state": "bogus"})  # dropped
    raw = dict(
        OK_BLOCK,
        seq_table={
            "name": "N" * 150,
            "current_line": 2,
            "total": 209,
            "curr_data_file": "C" * 120,
            "rows": many_rows,
        },
        als_info={
            "post_washes_a": 3,
            "post_washes_b": 2,
            "slow_plunger": True,
            "sample_overlap": False,
            "recommended_abort_wait_s": 95,
            "ignored_extra": 123,
        },
    )
    out = cs_status.clean_block(raw)
    st = out["seq_table"]
    assert st["name"] == "N" * 100
    assert st["current_line"] == 2
    assert st["total"] == 209
    assert st["curr_data_file"] == "C" * 80
    assert len(st["rows"]) == 199  # 200 raw rows inspected, 1 bogus dropped
    assert st["rows"][0]["state"] == "ended"
    assert len(st["rows"][0]["name"]) == 80
    assert len(st["rows"][0]["data_file"]) == 80
    assert st["rows"][1]["state"] == "running"

    als = out["als_info"]
    assert als == {
        "post_washes_a": 3,
        "post_washes_b": 2,
        "slow_plunger": True,
        "sample_overlap": False,
        "recommended_abort_wait_s": 95,
    }

    # Malformed values become None
    bad = cs_status.clean_block(dict(OK_BLOCK, seq_table="nope", als_info="nope"))
    assert bad["seq_table"] is None
    assert bad["als_info"] is None

    bad2 = cs_status.clean_block(dict(OK_BLOCK, seq_table={"name": "no rows"}, als_info={}))
    assert bad2["seq_table"] is None
    assert bad2["als_info"] is None

    # Bool rejected for int fields in als_info, slow_plunger defaults False
    coerced = cs_status.clean_block(dict(
        OK_BLOCK,
        als_info={"post_washes_a": True, "post_washes_b": -1, "slow_plunger": "yes",
                  "sample_overlap": 1, "recommended_abort_wait_s": False},
    ))
    assert coerced["als_info"] == {
        "post_washes_a": None,
        "post_washes_b": None,
        "slow_plunger": False,
        "sample_overlap": None,
        "recommended_abort_wait_s": None,
    }


def test_live_run_status_forwards_seq_table_and_als_info_only_when_present(cshub):
    now = utcnow()
    # Without seq_table/als_info -> not in run_status
    b1 = cs_status.clean_block(MACRO_BLOCK)
    cs_status.record_block("gc2", b1, db=cshub.db, now=now)
    rs1 = cs_status.live_summary()["gc2"]["run_status"]
    assert "seq_table" not in rs1 and "als_info" not in rs1

    # With seq_table and als_info -> forwarded in live_summary AND refresh_live
    seq_table = {
        "name": "GCHUB.S",
        "current_line": 1,
        "total": 2,
        "curr_data_file": "GC2_R000001",
        "rows": [
            {"line": 1, "vial": 1, "name": "Blank", "data_file": "GC2_R000001", "state": "running"},
            {"line": 2, "vial": 2, "name": "AF26", "data_file": "GC2_R000002", "state": "waiting"},
        ],
    }
    als_info = {
        "post_washes_a": 2,
        "post_washes_b": 2,
        "slow_plunger": False,
        "sample_overlap": True,
        "recommended_abort_wait_s": 75,
    }
    b2 = cs_status.clean_block(dict(
        MACRO_BLOCK,
        polled_at="2026-12-08T10:01:00",
        seq_table=seq_table,
        als_info=als_info,
    ))
    cs_status.record_block("gc2", b2, db=cshub.db, now=now + timedelta(seconds=5))
    rs2 = cs_status.live_summary()["gc2"]["run_status"]
    assert rs2["seq_table"] == seq_table
    assert rs2["als_info"] == als_info

    cs_status.reset_live()
    cs_status.refresh_live(db=cshub.db, now=now + timedelta(seconds=10))
    rs3 = cs_status.live_summary()["gc2"]["run_status"]
    assert rs3["seq_table"] == seq_table
    assert rs3["als_info"] == als_info


def test_heartbeat_answer_cs_sequence_rev_tracks_operator_edits_only(cshub):
    """v10.4.3 regression: normal run lifecycle (waiting -> starting -> running -> ended)
    must NEVER change rev (which previously caused seqrunner to immediately StopMethod its
    own brand-new block 1.5 s after RunSequence). Operator edits (remove, skip, reorder,
    add, vial edit) DO change rev, and /next(table=True) returns the exact same rev."""
    cshub.ready()
    seq_id, (r1, r2, r3, r4) = make_sequence(
        cshub.db,
        [
            {"name": "Blank", "kind": "blank", "vial": 1},
            {"name": "AF26", "kind": "qc", "vial": 2},
            {"name": "26-1183", "kind": "sample", "vial": 3},
            {"name": "26-1184", "kind": "sample", "vial": 4},
        ],
    )
    ans1 = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]
    assert ans1["id"] == seq_id and ans1["state"] == "running"
    assert ans1["rev"] == _expected_rev(cshub.db, seq_id)
    assert len(ans1["rev"]) == 12

    # Same state -> identical rev
    ans2 = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]
    assert ans2["rev"] == ans1["rev"]

    # Calling /next (transitions r1 waiting -> starting and fills method/data_file) keeps rev identical
    code, nxt = sequences.next_for_agent("gc2", seq_id, restarted=False, status=OK_BLOCK,
                                         table=True, db=cshub.db)
    assert code == 200 and nxt["decision"] == "go"
    assert nxt["rev"] == ans1["rev"]
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]["rev"] == ans1["rev"]

    # Normal run progression (starting -> running -> ended) NEVER changes rev
    cs_store.runs.update(r1, state="running", db=cshub.db)
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]["rev"] == ans1["rev"]
    cs_store.runs.update(r1, state="ended", db=cshub.db)
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]["rev"] == ans1["rev"]

    # Operator removing r4 changes rev
    cs_store.runs.update(r4, state="removed", db=cshub.db)
    ans3 = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]
    assert ans3["rev"] != ans1["rev"]
    assert ans3["rev"] == _expected_rev(cshub.db, seq_id)

    # Operator reordering remaining waiting runs (r2, r3) changes rev
    cs_store.runs.move(seq_id, [r3, r2], db=cshub.db)
    ans4 = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]
    assert ans4["rev"] != ans3["rev"]
    assert ans4["rev"] == _expected_rev(cshub.db, seq_id)

    # Operator skipping r2 changes rev; removing/skipping all runs -> sha1("")[:12]
    cs_store.runs.update(r2, state="skipped", db=cshub.db)
    ans5 = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]
    assert ans5["rev"] != ans4["rev"]
    cs_store.runs.update(r3, state="removed", db=cshub.db)
    cs_store.runs.update(r1, state="removed", db=cshub.db)
    ans6 = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]
    assert ans6["rev"] == hashlib.sha1(b"").hexdigest()[:12]


def test_abort_person_event_does_not_falsely_pause_sequence_as_chemstation_error(cshub):
    """v10.4.3 regression: ABORT_PERSON ('A run was stopped at the PC') fires on both user
    stops and the agent's own StopMethod during mid-block reloads; it must be recorded in
    cs_timeline without pausing the active sequence as 'ChemStation reported an error',
    while genuine instrument errors still pause."""
    cshub.ready()
    seq_id, (r1, _r2) = make_sequence(
        cshub.db,
        [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2}],
    )
    cs_store.runs.update(r1, state="running", attempt=1, data_file="GC2_R000001",
                         started_at=store.now_iso(), db=cshub.db)

    # 1. ABORT_PERSON stored in timeline, sequence stays running (no false 'error' pause)
    ev_person = {
        "seq": 50, "at": "2026-12-09T11:28:41", "kind": "error", "from": "RUN", "to": "PRERUN",
        "method": "SIMDISTB.M", "data_file": "GC2_R000001.D",
        "detail": "A run was stopped at the PC (vial 1); the sequence stopped",
    }
    assert cs_status.add_events("gc2", [ev_person], db=cshub.db) == 50
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "running" and seq["pause_reason"] is None
    assert any(e["detail"] == ev_person["detail"] for e in cs_store.timeline.list_for("gc2", db=cshub.db))

    # 2. Genuine instrument error STILL pauses the sequence with reason='error'
    ev_inst = {
        "seq": 51, "at": "2026-12-09T11:35:00", "kind": "error", "from": "RUN", "to": "NOTREADY",
        "method": "SIMDISTB.M", "data_file": "GC2_R000001.D",
        "detail": "A run was stopped by an instrument error (vial 1); the sequence stopped",
    }
    assert cs_status.add_events("gc2", [ev_inst], db=cshub.db) == 51
    seq2 = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq2["state"] == "paused" and seq2["pause_reason"] == "error"


def test_link_sample_auto_reconciles_waiting_unknown_and_timeout_failed(cshub):
    # 1. waiting run matched by X-GC-Run header + stem
    _s1, (r_wait,) = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    cs_store.runs.update(r_wait, state="waiting", attempt=1, data_file="GC2_R000101", db=cshub.db)
    cdf1 = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res1 = cshub.hub.submit(cdf1, instrument="gc2", run_id=r_wait, source_name="GC2_R000101.CDF")
    run1 = cs_store.runs.get(r_wait, db=cshub.db)
    assert run1["sample_id"] == res1.sample_id
    assert run1["state"] == "ended"
    assert run1["state_detail"] is None
    assert run1["note"] == "completed in ChemStation; matched by data file"
    assert run1["ended_at"] == _utc(INJECTED)

    # 2. unknown run matched by X-GC-Run-Folder
    _s2, (r_unk,) = make_sequence(
        cshub.db, [{"name": "26-1184", "kind": "sample", "vial": 4}], iid="gc1"
    )
    cs_store.runs.update(
        r_unk, state="unknown", attempt=1, data_file="GC1_R000102",
        state_detail="the GC PC shows no run in progress", db=cshub.db,
    )
    inj2 = datetime(2026, 9, 25, 15, 0, 0)
    cdf2 = cshub.hub.cdf(name="26-1184", injected=inj2)
    res2 = cshub.hub.submit(
        cdf2, instrument="gc1", source_name="SIGNAL01.cdf", run_folder="GC1_R000102.D"
    )
    run2 = cs_store.runs.get(r_unk, db=cshub.db)
    assert run2["sample_id"] == res2.sample_id
    assert run2["state"] == "ended"
    assert run2["state_detail"] is None
    assert run2["note"] == "completed in ChemStation; matched by data file"
    assert run2["ended_at"] == _utc(inj2)


@pytest.mark.parametrize(
    "detail",
    [None, "ChemStation did not start within 300 s", "run did not start", "timed out within 120s"],
)
def test_link_sample_auto_reconciles_timeout_or_blank_detail_failed_run(cshub, detail):
    _s, (rid,) = make_sequence(cshub.db, [{"name": "26-1185", "kind": "sample", "vial": 5}])
    cs_store.runs.update(
        rid, state="failed", state_detail=detail, attempt=1, data_file="GC2_R000103", db=cshub.db
    )
    cdf = cshub.hub.cdf(name="26-1185", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000103.CDF")
    run = cs_store.runs.get(rid, db=cshub.db)
    assert run["sample_id"] == res.sample_id
    assert run["state"] == "ended"
    assert run["state_detail"] is None
    assert run["note"] == "completed in ChemStation; matched by data file"


def test_link_sample_never_overwrites_aborted_resolved_or_name_time_runs(cshub):
    # Aborted run stays failed and sample is marked stopped
    _s1, (r_ab,) = make_sequence(cshub.db, [{"name": "26-1186", "kind": "sample", "vial": 6}])
    cs_store.runs.update(
        r_ab, state="failed", state_detail="aborted (the hub's abort)",
        attempt=1, data_file="GC2_R000201", db=cshub.db,
    )
    cdf_ab = cshub.hub.cdf(name="26-1186", injected=INJECTED)
    res_ab = cshub.hub.submit(cdf_ab, instrument="gc2", run_id=r_ab, source_name="GC2_R000201.CDF")
    assert cs_store.runs.get(r_ab, db=cshub.db)["state"] == "failed"
    assert store.samples.get(res_ab.sample_id, db=cshub.db)["status"] == "stopped"

    # Already-resolved run keeps its state
    _s2, (r_res,) = make_sequence(
        cshub.db, [{"name": "26-1187", "kind": "sample", "vial": 7}], iid="gc1"
    )
    cs_store.runs.update(
        r_res, state="unknown", resolution="skip", attempt=1, data_file="GC1_R000202", db=cshub.db
    )
    cdf_res = cshub.hub.cdf(name="26-1187", injected=datetime(2026, 9, 25, 16, 0, 0))
    cshub.hub.submit(cdf_res, instrument="gc1", run_id=r_res, source_name="GC1_R000202.CDF")
    assert cs_store.runs.get(r_res, db=cshub.db)["state"] == "unknown"

    # Non-exact _name_time_run fallback links sample_id without changing unknown state
    cs_store.sequences.update(_s1, state="finished", ended_at=store.now_iso(), db=cshub.db)
    _s3, (r_nt,) = make_sequence(cshub.db, [{"name": "26-1188", "kind": "sample", "vial": 8}])
    inj3 = datetime(2026, 9, 25, 17, 10, 0)
    cs_store.runs.update(
        r_nt, state="unknown", attempt=1, data_file="GC2_R000203",
        started_at=_utc(datetime(2026, 9, 25, 17, 8, 0)),
        ended_at=_utc(datetime(2026, 9, 25, 17, 20, 0)),
        db=cshub.db,
    )
    cdf_nt = cshub.hub.cdf(name="26-1188", injected=inj3)
    res_nt = cshub.hub.submit(cdf_nt, instrument="gc2", source_name="MANUAL_EXPORT.CDF")
    run_nt = cs_store.runs.get(r_nt, db=cshub.db)
    assert run_nt["sample_id"] == res_nt.sample_id
    assert run_nt["state"] == "unknown"


# ── 3. sequences.py: reconcile() and skip_runs() ────────────────────────────

def test_reconcile_matches_by_source_name_and_sample_id_skips_aborted_and_finishes(cshub):
    cshub.ready()
    seq_id, (r1, r2, r3, r4) = make_sequence(
        cshub.db,
        [
            {"name": "26-2001", "kind": "sample", "vial": 3},
            {"name": "26-2002", "kind": "sample", "vial": 4},
            {"name": "26-2003", "kind": "sample", "vial": 5},
            {"name": "26-2004", "kind": "sample", "vial": 6},
        ],
        state="paused",
    )
    # Create matching samples directly in DB
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            s1 = store.samples.insert_received(
                "gc2", "26-2001", "2026-12-01 09:10:00", "cdf",
                cdf_sha256="1" * 64, cdf_path="cdf/gc2/1.CDF",
                source_name="gc2_r000011.cdf", method_name=METHOD, status="final", db=conn,
            )
            s2 = store.samples.insert_received(
                "gc2", "26-2002", "2026-12-01 09:20:00", "cdf",
                cdf_sha256="2" * 64, cdf_path="cdf/gc2/2.CDF",
                source_name="SIGNAL01.CDF", method_name=METHOD, status="final", db=conn,
            )
            s3 = store.samples.insert_received(
                "gc2", "26-2003", "2026-12-01 09:30:00", "cdf",
                cdf_sha256="3" * 64, cdf_path="cdf/gc2/3.CDF",
                source_name="GC2_R000013.CDF", method_name=METHOD, status="final", db=conn,
            )

    # r1: waiting, matches s1 by source_name stem case-insensitively
    cs_store.runs.update(r1, state="waiting", attempt=1, data_file="GC2_R000011", db=cshub.db)
    # r2: unknown, already has sample_id=s2 set
    cs_store.runs.update(
        r2, state="unknown", attempt=1, data_file="GC2_R000012", sample_id=s2, db=cshub.db
    )
    # r3: deliberately aborted -> MUST NOT be reconciled even though a sample exists
    cs_store.runs.update(
        r3, state="failed", state_detail="aborted by operator",
        attempt=1, data_file="GC2_R000013", db=cshub.db,
    )
    # r4: failed timeout, no matching CDF -> stays failed
    cs_store.runs.update(
        r4, state="failed", state_detail="did not start within 300 s",
        attempt=1, data_file="GC2_R000014", db=cshub.db,
    )

    out = sequences.reconcile(seq_id, by="Ryan", db=cshub.db)
    assert out["reconciled"] == 2
    by_id = {r["id"]: r for r in out["runs"]}
    assert by_id[r1]["state"] == "ended"
    assert by_id[r1]["sample_id"] == s1
    assert by_id[r1]["note"] == "reconciled from completed CDF"
    assert by_id[r1]["state_detail"] is None
    assert by_id[r1]["ended_at"] == _utc(datetime(2026, 12, 1, 9, 10, 0))

    assert by_id[r2]["state"] == "ended"
    assert by_id[r2]["sample_id"] == s2
    assert by_id[r2]["note"] == "reconciled from completed CDF"

    assert by_id[r3]["state"] == "failed"
    assert by_id[r4]["state"] == "failed"
    assert out["sequence"]["state"] == "paused"  # r3 and r4 still unsettled

    events = store.instrument_events.list("gc2", db=cshub.db)
    rec_ev = next(
        e for e in events
        if e["kind"] == "sequence_edited" and (e.get("detail") or {}).get("action") == "reconcile"
    )
    assert rec_ev["detail"] == {"sequence_id": seq_id, "action": "reconcile", "reconciled": 2}


def test_reconcile_finishes_sequence_when_all_runs_reconciled(cshub):
    cshub.ready()
    seq_id, (r1,) = make_sequence(
        cshub.db, [{"name": "26-2010", "kind": "sample", "vial": 3}], state="running"
    )
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            s1 = store.samples.insert_received(
                "gc2", "26-2010", "2026-12-01 10:00:00", "cdf",
                cdf_sha256="4" * 64, cdf_path="cdf/gc2/4.CDF",
                source_name="GC2_R000021.CDF", method_name=METHOD, status="final", db=conn,
            )
    cs_store.runs.update(
        r1, state="failed", state_detail="did not start within 300 s",
        attempt=1, data_file="GC2_R000021", db=cshub.db,
    )
    out = sequences.reconcile(seq_id, by="Ryan", db=cshub.db)
    assert out["reconciled"] == 1
    assert out["sequence"]["state"] == "finished"
    assert out["runs"][0]["sample_id"] == s1

    # Reconciling a finished sequence is refused
    with pytest.raises(cs_status.Refused) as exc:
        sequences.reconcile(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "not-active"


def test_skip_runs_allows_in_table_when_online_and_wakes_agent(cshub):
    cshub.ready()
    cshub.heartbeat("gc2", block=MACRO_BLOCK)
    seq_id, (s1, s2, qc, s3) = make_sequence(
        cshub.db,
        [
            {"name": "26-3001", "kind": "sample", "vial": 3},
            {"name": "26-3002", "kind": "sample", "vial": 4},
            {"name": "AF26", "kind": "qc", "vial": 2},
            {"name": "26-3003", "kind": "sample", "vial": 5},
        ],
    )
    # Give s1 a table go so s2 & qc are leased in_table while s3 is waiting outside the table
    # First seed a passing QC so sample s1 can go
    qc_sid = cshub.final_sample("gc2", "AF26", "2026-12-01 07:00:00")
    cs_store.verdicts.add(
        sample_id=qc_sid, revision=1, instrument_id="gc2", run_id=None, qc_name="AF26",
        injection_dt="2026-12-01 07:00:00", at=store.now_iso(), outcome="pass",
        reason="ok", cuts=[], limits={}, first=True, db=cshub.db,
    )
    code, body = sequences.next_for_agent(
        "gc2", seq_id, restarted=False, status=MACRO_BLOCK, db=cshub.db, table=True
    )
    assert code == 200 and body["decision"] == "go"
    assert [r["id"] for r in body["table"]] == [s2, qc]

    # Skipping s3 (NOT in table) -> reloading_table=False, no wake
    rev_before = cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]["rev"]
    out1 = sequences.skip_runs(seq_id, [s3], by="Ryan", db=cshub.db)
    assert out1["removed"] == [s3]
    assert out1["reloading_table"] is False
    assert cs_store.requests.list_for("gc2", db=cshub.db) == []
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"]["rev"] != rev_before

    # Skipping s2 (IN table while agent is online & running!) -> ALLOWED, reloading_table=True, wakes agent
    out2 = sequences.skip_runs(seq_id, [s2], by="Ryan", db=cshub.db)
    assert out2["removed"] == [s2]
    assert out2["reloading_table"] is True
    r_s2 = cs_store.runs.get(s2, db=cshub.db)
    assert r_s2["state"] == "removed" and r_s2["leased_at"] is None
    reqs = cs_store.requests.list_for("gc2", db=cshub.db)
    assert [r["op"] for r in reqs] == ["wake"]

    events = store.instrument_events.list("gc2", db=cshub.db)
    ev = next(e for e in events if e["kind"] == "sequence_edited" and e["detail"].get("reloading_table"))
    assert ev["detail"] == {
        "removed": [s2], "sequence_id": seq_id, "bulk_skip": True, "reloading_table": True,
    }


def test_skip_runs_refuses_in_flight_offline_leased_and_qc_first(cshub):
    cshub.ready()
    seq_id, (blank, qc, s1, s2) = make_sequence(
        cshub.db,
        [
            {"name": "Blank", "kind": "blank", "vial": 1},
            {"name": "AF26", "kind": "qc", "vial": 2},
            {"name": "26-3010", "kind": "sample", "vial": 3},
            {"name": "26-3011", "kind": "sample", "vial": 4},
        ],
    )
    # 1. qc-first refusal rolls back
    with pytest.raises(cs_status.Refused) as exc_qc:
        sequences.skip_runs(seq_id, [qc], by="Ryan", db=cshub.db)
    assert exc_qc.value.reason == "qc-first"
    assert cs_store.runs.get(qc, db=cshub.db)["state"] == "waiting"

    # 2. Give blank a go (leases qc)
    code, body = sequences.next_for_agent(
        "gc2", seq_id, restarted=False, status=None, db=cshub.db
    )
    assert code == 200 and body["run"]["id"] == blank
    assert [r["id"] for r in body["lease"]] == [qc]

    # Refuses in-flight run (not-waiting)
    with pytest.raises(cs_status.Refused) as exc_nf:
        sequences.skip_runs(seq_id, [blank], by="Ryan", db=cshub.db)
    assert exc_nf.value.reason == "not-waiting"

    # 3. Make agent offline -> leased qc is refused with "leased"
    with store.connection(cshub.db) as conn:
        conn.execute(
            "UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
            (store._ts(utcnow() - timedelta(minutes=10)),),
        )
    # Remove samples first so qc-first wouldn't trigger, then try skipping leased qc offline
    sequences.skip_runs(seq_id, [s1, s2], by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.Refused) as exc_lease:
        sequences.skip_runs(seq_id, [qc], by="Ryan", db=cshub.db)
    assert exc_lease.value.reason == "leased"

    # Bad input
    with pytest.raises(cs_status.BadRequest):
        sequences.skip_runs(seq_id, [], by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        sequences.skip_runs(seq_id, [999999], by="Ryan", db=cshub.db)


# ── 4. sequences_api.py routes + web_auth.route_class ───────────────────────

def test_web_auth_route_class_for_new_routes():
    assert web_auth.route_class("/wallboard") == "session"
    assert web_auth.route_class("/api/instruments/gc2/drift") == "session"
    assert web_auth.route_class("/api/admin/sequences/1/reconcile") == "session"
    assert web_auth.route_class("/api/admin/sequences/1/skip-runs") == "session"


def test_new_api_and_wallboard_routes(cshub, tmp_path, monkeypatch):
    pw = set_admin_password(cshub.db, monkeypatch)
    tpl = tmp_path / "templates"
    tpl.mkdir()
    (tpl / "wallboard.html").write_text("WALLBOARD {{ app_version }}|{{ nav }}", encoding="utf-8")

    app = flask.Flask(__name__, template_folder=str(tpl))
    app.register_blueprint(sequences_api.bp)
    client = app.test_client()

    # GET /wallboard
    wb = client.get("/wallboard")
    assert wb.status_code == 200
    assert "WALLBOARD" in wb.get_data(as_text=True)

    # GET /api/instruments/<iid>/drift
    dr = client.get("/api/instruments/gc2/drift")
    assert dr.status_code == 200 and dr.headers["Cache-Control"] == "no-store"
    assert dr.get_json() == {"instrument_id": "gc2", "blanks": [], "qcs": []}
    assert client.get("/api/instruments/nope/drift").status_code == 404

    # Admin auth required on reconcile & skip-runs
    cshub.ready()
    seq_id, (blank, qc, s1, s2) = make_sequence(
        cshub.db,
        [
            {"name": "Blank", "kind": "blank", "vial": 1},
            {"name": "AF26", "kind": "qc", "vial": 2},
            {"name": "26-4001", "kind": "sample", "vial": 3},
            {"name": "26-4002", "kind": "sample", "vial": 4},
        ],
    )
    for path in (
        f"/api/admin/sequences/{seq_id}/reconcile",
        f"/api/admin/sequences/{seq_id}/skip-runs",
    ):
        assert client.post(path, json={"password": "wrong"}).status_code == 403
        assert client.post(path, data="x").status_code == 415

    # POST /api/admin/sequences/<id>/reconcile
    r_rec = client.post(f"/api/admin/sequences/{seq_id}/reconcile", json={"password": pw})
    assert r_rec.status_code == 200 and r_rec.get_json()["reconciled"] == 0
    assert client.post("/api/admin/sequences/999999/reconcile", json={"password": pw}).status_code == 404

    # POST /api/admin/sequences/<id>/skip-runs
    r_bad = client.post(
        f"/api/admin/sequences/{seq_id}/skip-runs", json={"password": pw, "run_ids": []}
    )
    assert r_bad.status_code == 400
    r_qc = client.post(
        f"/api/admin/sequences/{seq_id}/skip-runs", json={"password": pw, "run_ids": [qc]}
    )
    assert r_qc.status_code == 409 and r_qc.get_json()["reason"] == "qc-first"
    r_ok = client.post(
        f"/api/admin/sequences/{seq_id}/skip-runs", json={"password": pw, "run_ids": [s1, s2]}
    )
    assert r_ok.status_code == 200
    body = r_ok.get_json()
    assert body["removed"] == [s1, s2] and body["reloading_table"] is False


def test_clean_block_and_live_summary_preserve_method_timings(cshub):
    raw = dict(
        MACRO_BLOCK,
        stage="Post-run (processing the run)",
        run_time_min=1.0,
        run_time_at="2026-12-09 10:15:00",
        polled_at="2026-12-09 10:15:00",
        expected_run_min=11.6,
        method_timings={
            "run_min": 11.6,
            "postrun_min": 2.0,
            "equil_min": 0.5,
            "notready_min": 3.5,
            "inject_min": 0.85,
            "ignored": 999,
        },
    )
    cleaned = cs_status.clean_block(raw)
    assert cleaned["method_timings"] == {
        "run_min": 11.6,
        "postrun_min": 2.0,
        "equil_min": 0.5,
        "notready_min": 3.5,
        "inject_min": 0.85,
    }
    rs = cs_status._live_run_status(cleaned, "2026-12-09T18:15:00Z")
    assert rs["method_timings"] == cleaned["method_timings"]
    # Invalid / empty dict drops cleanly to None
    assert cs_status.clean_block(dict(MACRO_BLOCK, method_timings={"bad": 1}))["method_timings"] is None
