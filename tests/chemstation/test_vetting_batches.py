"""Lane W (spec D19, §23 "Batches, however the GC ran"): a GC's held results
grouped by the QC run that covers them (the nearest QC sample before them on
that GC), linked to a hub sequence or run by hand at ChemStation; each batch
with its QC's result, cuts against LEM's last known limits and the hub's
verdict; and the results that went out before vetting turned on."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from lane_h_helpers import cshub, make_sequence, qc_row  # noqa: F401

import cs_status
import cs_store
import qc_check
import store
import vetting


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


def _hold(cshub, *sids):
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            for sid in sids:
                cs_store.vetting.hold(sid, db=conn)


def _af26(cshub, dt, *, judge=True, **kw) -> int:
    sid = cshub.final_sample("gc2", "AF26", dt, qc_row(**kw))
    if judge:
        qc_check.on_final(sid, db=cshub.db)
    return sid


def _sample(cshub, lab, dt, **kw) -> int:
    return cshub.final_sample("gc2", lab, dt, **kw)


def _ids(batch) -> list:
    return [s["sample_id"] for s in batch["samples"]]


def test_held_samples_are_grouped_by_the_qc_before_them(cshub, no_lem):
    cshub.seed_limits()
    q1 = _af26(cshub, "2026-12-03 08:00:00")
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    b = _sample(cshub, "26-1181", "2026-12-03 09:00:00")
    q2 = _af26(cshub, "2026-12-03 09:30:00", fail="90% Recovery")
    c = _sample(cshub, "26-1182", "2026-12-03 10:00:00")
    _hold(cshub, c, a, q2, b)                     # q1 went out before vetting turned on
    got = vetting.batches("gc2", db=cshub.db)
    assert [bt["qc"]["sample_id"] for bt in got] == [q1, q2]
    assert [_ids(bt) for bt in got] == [[a, b], [q2, c]]       # the QC is in its own batch
    first, second = got
    assert first["qc"]["outcome"] == "pass" and first["needs_override"] is False
    assert first["qc"]["held"] is False and first["qc"]["lab_id"] == "AF26"
    assert second["qc"]["outcome"] == "fail" and second["needs_override"] is True
    assert second["qc"]["held"] is True
    assert "90% Recovery" in second["qc"]["reason"]
    cut = next(x for x in second["qc"]["cuts"] if x["test"].endswith("90% Recovery"))
    assert cut["ok"] is False and cut["value"] < cut["low"]
    assert second["qc"]["limits_source"] == "verdict"
    kinds = {s["sample_id"]: s["kind"] for s in second["samples"]}
    assert kinds == {q2: "qc", c: "sample"}


def test_samples_with_no_qc_before_them_form_an_unjudged_batch(cshub, no_lem):
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    blank = _sample(cshub, "Blank", "2026-12-03 08:00:00", is_blank=1)
    _hold(cshub, a, blank)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc"] is None and bt["needs_override"] is True
    assert _ids(bt) == [blank, a]
    assert bt["samples"][0]["kind"] == "blank"


def test_a_qc_without_a_verdict_shows_its_cuts_against_the_last_known_limits(cshub, no_lem):
    cshub.seed_limits(at=datetime.now(timezone.utc) - timedelta(days=3))     # old limits
    q = _af26(cshub, "2026-12-03 08:00:00")             # judged: no-verdict (limits > 24 h)
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    _hold(cshub, q, a)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc"]["outcome"] == "no-verdict" and bt["needs_override"] is True
    assert "more than 24 hours old" in bt["qc"]["reason"]
    assert bt["qc"]["limits_source"] == "last-known" and len(bt["qc"]["cuts"]) == 5
    assert all(c["ok"] for c in bt["qc"]["cuts"])
    assert bt["qc"]["limits_fetched_at"]


def test_a_qc_never_judged_is_not_judged(cshub, no_lem):
    cshub.seed_limits()
    q = _af26(cshub, "2026-12-03 08:00:00", judge=False)
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    _hold(cshub, a)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc"]["sample_id"] == q and bt["qc"]["outcome"] is None
    assert bt["qc"]["reason"] == "The hub has no verdict for this QC."
    assert bt["needs_override"] is True and len(bt["qc"]["cuts"]) == 5


def test_hand_runs_and_hub_sequences_batch_the_same_way(cshub, no_lem):
    cshub.seed_limits()
    q_hand = _af26(cshub, "2026-12-03 08:00:00")
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    q_hub = _af26(cshub, "2026-12-03 09:30:00")
    b = _sample(cshub, "26-1181", "2026-12-03 10:00:00")
    seq_id, (qr, sr) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1181", "kind": "sample", "vial": 13}])
    cs_store.runs.update(qr, sample_id=q_hub, state="ended", db=cshub.db)
    cs_store.runs.update(sr, sample_id=b, state="ended", db=cshub.db)
    _hold(cshub, a, b)
    hand, hub = vetting.batches("gc2", db=cshub.db)
    assert hand["qc"]["sample_id"] == q_hand and hand["sequence"] is None
    assert hub["qc"]["sample_id"] == q_hub and hub["sequence"] == {"id": seq_id,
                                                                    "name": f"Hub sequence {seq_id}"}


def test_a_sample_run_named_like_the_qc_is_not_a_qc(cshub, no_lem):
    cshub.seed_limits()
    q = _af26(cshub, "2026-12-03 08:00:00")
    fake = _sample(cshub, "AF26", "2026-12-03 09:00:00")
    _, (run,) = make_sequence(cshub.db, [{"name": "AF26", "kind": "sample", "vial": 13}])
    cs_store.runs.update(run, sample_id=fake, db=cshub.db)
    _hold(cshub, fake)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc"]["sample_id"] == q and _ids(bt) == [fake]


def test_approved_and_other_gcs_samples_are_not_in_the_batches(cshub, no_lem):
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    b = _sample(cshub, "26-1181", "2026-12-03 09:00:00")
    other = cshub.final_sample("gc1", "26-1182", "2026-12-03 09:00:00")
    _hold(cshub, a, b, other)
    store.samples.update(a, vetted_at=store.now_iso(), vetted_by="Ryan C", db=cshub.db)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert _ids(bt) == [b]
    assert vetting.batches("gc3", db=cshub.db) == []


def test_sent_before_lists_results_exported_after_since(cshub):
    early = _sample(cshub, "26-1170", "2026-12-03 06:00:00")
    late = _sample(cshub, "26-1171", "2026-12-03 08:00:00")
    held = _sample(cshub, "26-1172", "2026-12-03 08:30:00")
    for sid in (early, late):
        with store.connection(cshub.db) as conn:
            with store.write_txn(conn):
                store.export_rows.append_pending(conn, "gc2", sid, 1, "line")
    assert vetting.sent_before("gc2", db=cshub.db) == {"total": 0, "samples": []}   # off
    since = datetime(2026, 12, 3, 7, 0).astimezone().astimezone(timezone.utc)
    vetting.turn_on("gc2", by=vetting.LEM_CHECK_BY, reason="lem-stopped", since=since,
                    db=cshub.db)
    _hold(cshub, held)
    got = vetting.sent_before("gc2", db=cshub.db)
    assert got["total"] == 1 and [s["sample_id"] for s in got["samples"]] == [late]
    assert got["samples"][0]["lab_id"] == "26-1171"


def test_the_overview_lists_every_gc(cshub, no_lem):
    vetting.turn_on("gc2", by="Ryan C", reason="LEM down", db=cshub.db)
    a = _sample(cshub, "26-1180", "2026-12-03 08:30:00")
    _hold(cshub, a)
    got = vetting.overview(db=cshub.db)
    by = {g["instrument_id"]: g for g in got["instruments"]}
    assert set(by) == {"gc1", "gc2"}                       # enabled GCs
    assert by["gc2"]["on"] is True and by["gc2"]["waiting"] == 1
    assert len(by["gc2"]["batches"]) == 1 and by["gc2"]["sent_before"]["total"] == 0
    assert by["gc1"]["on"] is False and by["gc1"]["batches"] == []
    assert got["waiting"] == 1
    assert cs_status.parse_iso(by["gc2"]["since"]) is not None


# ── review ruling 5: a QC that no longer vouches for the batch ───────────────

def test_a_qc_more_than_24_hours_before_counts_as_no_qc(cshub, no_lem):
    cshub.seed_limits()
    q = _af26(cshub, "2026-12-01 08:00:00")
    a = _sample(cshub, "26-1180", "2026-12-01 09:00:00")
    b = _sample(cshub, "26-1181", "2026-12-02 08:00:01")         # 24 h and a second after it
    _hold(cshub, a, b)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc"]["outcome"] == "pass" and bt["needs_override"] is True
    assert bt["qc_problem"] == {"code": "old",
                                "text": "This QC ran more than 24 hours before some of these results."}


def test_a_qc_within_24_hours_still_counts(cshub, no_lem):
    cshub.seed_limits()
    _af26(cshub, "2026-12-01 08:00:00")
    a = _sample(cshub, "26-1180", "2026-12-02 08:00:00")          # exactly 24 h
    _hold(cshub, a)
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc_problem"] is None and bt["needs_override"] is False


def test_a_calibration_saved_after_the_qc_counts_as_no_qc(cshub, no_lem):
    cshub.seed_limits()
    _af26(cshub, "2026-12-03 08:00:00")
    a = _sample(cshub, "26-1180", "2026-12-03 10:00:00")
    _hold(cshub, a)
    before = datetime(2026, 12, 3, 7, 0).astimezone().astimezone(timezone.utc)
    store.instrument_events.add(cshub.db, "gc2", "calibration_saved", by="Ryan C",
                                at=cs_status.iso(before))
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["qc_problem"] is None                                # saved before the QC: fine
    after = datetime(2026, 12, 3, 9, 0).astimezone().astimezone(timezone.utc)
    store.instrument_events.add(cshub.db, "gc2", "calibration_saved", by="Ryan C",
                                at=cs_status.iso(after))
    (bt,) = vetting.batches("gc2", db=cshub.db)
    assert bt["needs_override"] is True
    assert bt["qc_problem"] == {"code": "calibrated",
                                "text": "The calibration was saved after this QC ran."}
    with pytest.raises(cs_status.Refused) as got:
        vetting.approve([a], by="Ryan C", comment="checked it", override_qc=False, db=cshub.db)
    assert got.value.reason == "qc" and "calibration was saved after this QC" in got.value.message
    out = vetting.approve([a], by="Ryan C", comment="checked it", override_qc=True, db=cshub.db)
    assert out["qc_overridden"] is True


# ── review ruling 6: the overview's cost does not grow with each held sample ──

def test_three_hundred_held_samples_render_with_bounded_connections_and_queries(cshub, no_lem,
                                                                                monkeypatch):
    cshub.seed_limits()
    _af26(cshub, "2026-12-03 06:00:00")
    ids = [cshub.final_sample("gc2", f"26-{2000 + i}", f"2026-12-03 07:{i // 60:02d}:{i % 60:02d}")
           for i in range(300)]
    _hold(cshub, *ids)
    store.sample_cache.put(ids[0], flags='[{"name": "Early High-Signal"}]', db=cshub.db)
    opened, statements = [], []
    real = store.open_db

    def counting(*a, **k):
        conn = real(*a, **k)
        opened.append(1)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(store, "open_db", counting)
    got = vetting.overview(db=cshub.db)
    gc2 = next(g for g in got["instruments"] if g["instrument_id"] == "gc2")
    assert sum(len(b["samples"]) for b in gc2["batches"]) == 300 and got["waiting"] == 300
    assert gc2["batches"][0]["samples"][0]["flags"] == ["Early High-Signal"]
    assert len(opened) == 1, len(opened)                      # one connection for the whole read
    assert len(statements) <= 60, len(statements)             # not one (or more) per sample


def test_sent_before_lists_the_newest_first_with_the_total(cshub):
    """Review nit: the newest N (200 on the page) with the total."""
    ids = [_sample(cshub, f"26-11{i}", f"2026-12-03 08:{i:02d}:00") for i in range(5)]
    for sid in ids:
        with store.connection(cshub.db) as conn:
            with store.write_txn(conn):
                store.export_rows.append_pending(conn, "gc2", sid, 1, "line")
    since = datetime(2026, 12, 3, 7, 0).astimezone().astimezone(timezone.utc)
    vetting.turn_on("gc2", by=vetting.LEM_CHECK_BY, reason="lem-stopped", since=since, db=cshub.db)
    got = vetting.sent_before("gc2", db=cshub.db, limit=2)
    assert got["total"] == 5 and [s["sample_id"] for s in got["samples"]] == [ids[4], ids[3]]
