"""Spec §8 / contract §5: X-GC-Run links a sample to its run in submit's
transaction (only a run of the token's instrument, matching the file's stem or
the CDF's Lab ID); without it, by name and injection time (± 2 min)."""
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
    other = cshub.hub.cdf(name="26-1183", injected=datetime(2026, 9, 25, 14, 25, 0))
    cshub.hub.submit(other, instrument="gc2", source_name="GC2_R000001.CDF")   # no header either
    assert _linked(cshub.db, rid) is None


def test_the_d_folder_header_links(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf",
                           run_folder="gc2_r000001.D")
    assert _linked(cshub.db, rid) == res.sample_id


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
    """No X-GC-Run header: the run's name, its start..end (± 2 min) and its
    current data file (the file's stem) link it."""
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 14, 22), end=datetime(2026, 9, 25, 14, 40))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", source_name="GC2_R000001.CDF")
    assert _linked(cshub.db, rid) == res.sample_id


def test_name_and_time_without_the_data_file_is_not_linked(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 14, 22), end=datetime(2026, 9, 25, 14, 40))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", source_name="manual.CDF")
    assert _linked(cshub.db, rid) is None


def test_name_but_wrong_time_is_not_linked(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 17, 0), end=datetime(2026, 9, 25, 17, 20))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", source_name="GC2_R000001.CDF")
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
