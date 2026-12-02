"""Spec §8 / contract §5, plan §3.9 "Attempts": with X-GC-Run (or
X-GC-Run-Folder) a sample links to its run in submit's transaction only when
the file's stem (or .D folder) is the run's CURRENT data file (a run of the
token's instrument); without a header, by the run's name (the CDF's Lab ID)
and its CURRENT attempt's start..end (± 2 min), whatever the file is called
(where ChemStation's export lands and its name are phase-0 unknowns)."""
from __future__ import annotations

import hashlib
import urllib.parse
from datetime import datetime, timezone

import pytest

pytest.importorskip("netCDF4")
flask = pytest.importorskip("flask")

from lane_h_helpers import cshub, make_sequence  # noqa: F401,E402

import cs_status  # noqa: E402
import cs_store  # noqa: E402
import sequences  # noqa: E402
import ingest_api  # noqa: E402
import store  # noqa: E402

INJECTED = datetime(2026, 9, 25, 14, 23, 0)          # the fixture CDF's local time


def _utc(local_naive: datetime) -> str:
    return store._ts(local_naive.astimezone(timezone.utc))


def _run(db, *, iid="gc2", name="26-1183", data_file="GC2_R000001", start=None, end=None):
    _seq, (rid,) = make_sequence(db, [{"name": name, "kind": "sample"}], iid=iid)
    start = start or datetime(2026, 9, 25, 14, 20)
    cs_store.runs.update(rid, state="ended" if end else "running", attempt=1, data_file=data_file,
                         started_at=_utc(start), ended_at=_utc(end) if end else None, db=db)
    return rid


def _linked(db, rid):
    return cs_store.runs.get(rid, db=db)["sample_id"]


def test_header_and_matching_stem_link(cshub):
    rid = _run(cshub.db)
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")
    assert res.outcome == "created" and _linked(cshub.db, rid) == res.sample_id


def test_the_lab_id_alone_never_links(cshub):
    """Plan §3.9 "Attempts": only the run's current data file (the stem or the
    .D folder) links a CDF; the Lab ID alone could be an older attempt's."""
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 9, 0), end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf")
    assert _linked(cshub.db, rid) is None


def test_an_old_attempts_cdf_never_links_to_the_retried_run(cshub):
    rid = _run(cshub.db, data_file="GC2_R000001_2", start=datetime(2026, 9, 25, 14, 20))
    cs_store.runs.update(rid, attempt=2, db=cshub.db)
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)          # attempt 1's file, late
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF",
                     run_folder="GC2_R000001.D")
    assert _linked(cshub.db, rid) is None


def test_after_a_retry_the_old_attempts_cdf_never_links_by_name_and_time(cshub):
    """Attempt 1 ran 14:20-14:40 and its CDF (injected 14:23) arrives only
    after a person chose Retry: the retry cleared the old window, so it links
    neither before attempt 2 starts nor once attempt 2 runs (from 15:00);
    attempt 2's own CDF links by name and time."""
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 14, 20), end=datetime(2026, 9, 25, 14, 40))
    seq_id = cs_store.runs.get(rid, db=cshub.db)["sequence_id"]
    cs_store.runs.update(rid, state="unknown", db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="unknown", db=cshub.db)
    sequences.resolve_run(seq_id, rid, action="retry", by="Ryan", db=cshub.db)
    run = cs_store.runs.get(rid, db=cshub.db)
    assert run["started_at"] is None and run["ended_at"] is None and run["data_file"] is None
    old = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(old, instrument="gc2", source_name="SIGNAL01.cdf")
    assert _linked(cshub.db, rid) is None
    cs_store.runs.update(rid, state="running", attempt=2, data_file="GC2_R000001_2",
                         started_at=_utc(datetime(2026, 9, 25, 15, 0)), db=cshub.db)
    again = cshub.hub.cdf(name="26-1183", injected=datetime(2026, 9, 25, 14, 30, 0))
    cshub.hub.submit(again, instrument="gc2", source_name="SIGNAL01.cdf")   # attempt 1's window
    assert _linked(cshub.db, rid) is None
    new = cshub.hub.cdf(name="26-1183", injected=datetime(2026, 9, 25, 15, 3, 0))
    res = cshub.hub.submit(new, instrument="gc2", source_name="SIGNAL01.cdf")
    assert _linked(cshub.db, rid) == res.sample_id


def test_the_d_folder_header_links(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf",
                           run_folder="gc2_r000001.D")
    assert _linked(cshub.db, rid) == res.sample_id


def test_the_folder_header_alone_links_case_insensitively(cshub):
    """X-GC-Run-Folder without a usable X-GC-Run: the folder name minus .D is
    the run's current data file (case-insensitive)."""
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", source_name="SIGNAL01.cdf",
                           run_folder="gc2_r000001.d")
    assert _linked(cshub.db, rid) == res.sample_id


def test_a_folder_header_alone_that_matches_nothing_falls_back_to_name_and_time(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 14, 20))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", source_name="SIGNAL01.cdf",
                           run_folder="SOMETHING_ELSE.D")
    assert _linked(cshub.db, rid) == res.sample_id


def test_a_folder_header_alone_matching_nothing_out_of_the_window_is_not_linked(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 9, 0), end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", source_name="SIGNAL01.cdf",
                     run_folder="SOMETHING_ELSE.D")
    assert _linked(cshub.db, rid) is None


def test_another_runs_folder_is_not_enough(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf",
                     run_folder="GC2_R000002.D")
    assert _linked(cshub.db, rid) is None


def test_another_instruments_run_is_never_linked(cshub):
    rid = _run(cshub.db, iid="gc1")
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")
    assert _linked(cshub.db, rid) is None


def test_stem_and_name_both_differ_then_no_header_link(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="OTHER.CDF")
    assert _linked(cshub.db, rid) is None


def test_name_and_time_fallback(cshub):
    """No X-GC-Run header: the run's name and its start..end (± 2 min) link
    it, whatever the file is called."""
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 14, 22), end=datetime(2026, 9, 25, 14, 40))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", source_name="manual.CDF")
    assert _linked(cshub.db, rid) == res.sample_id


def test_name_but_wrong_time_is_not_linked(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 17, 0), end=datetime(2026, 9, 25, 17, 20))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", source_name="manual.CDF")
    assert _linked(cshub.db, rid) is None


def test_a_failed_link_never_loses_the_sample(cshub, monkeypatch):
    rid = _run(cshub.db)
    monkeypatch.setattr(cs_status, "link_sample", lambda *a, **k: 1 / 0)
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")
    assert res.outcome == "created" and store.samples.get(res.sample_id, db=cshub.db)
    assert _linked(cshub.db, rid) is None


@pytest.fixture()
def client(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    return app.test_client()


def _ingest(client, token, body, filename, run_header=None, folder=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream",
               "X-GC-SHA256": hashlib.sha256(body).hexdigest(), "X-GC-Mtime": "2026-09-25T14:30:00",
               "X-GC-Filename": urllib.parse.quote(filename)}
    if run_header is not None:
        headers["X-GC-Run"] = run_header
    if folder is not None:
        headers["X-GC-Run-Folder"] = folder
    return client.post("/api/ingest", data=body, headers=headers)


def test_ingest_passes_the_header(client, cshub):
    rid = _run(cshub.db)
    body = cshub.hub.cdf(name="26-1183", injected=INJECTED).read_bytes()
    r = _ingest(client, cshub.tokens["gc2"], body, "GC2_R000001.CDF", str(rid))
    assert r.status_code == 201 and _linked(cshub.db, rid) == r.get_json()["sample_id"]


def test_ingest_passes_the_folder_header(client, cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    body = cshub.hub.cdf(name="26-1183", injected=INJECTED).read_bytes()
    r = _ingest(client, cshub.tokens["gc2"], body, "SIGNAL01.cdf", str(rid),
                folder=urllib.parse.quote("GC2_R000001.D"))
    assert r.status_code == 201 and _linked(cshub.db, rid) == r.get_json()["sample_id"]


@pytest.mark.parametrize("bad", ["abc", "-1", "1e3", "9" * 30, " "])
def test_a_garbled_header_is_ignored(client, cshub, bad):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 9, 0), end=datetime(2026, 9, 25, 9, 30))
    body = cshub.hub.cdf(name="26-1183", injected=INJECTED).read_bytes()
    r = _ingest(client, cshub.tokens["gc2"], body, "GC2_R000001.CDF", bad)
    assert r.status_code == 201 and _linked(cshub.db, rid) is None
