"""v9.6: GET /api/instruments/<iid>/tray, the sampler on the Instruments
cards and the GC page: the GC's rack (its "Tray and vials" settings) and the
view of its active sequence, else its draft, else none (sequences.view's
own answer, so the cards draw exactly what the Run page draws)."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import cs_settings  # noqa: E402
import sequences  # noqa: E402
import sequences_api  # noqa: E402


@pytest.fixture()
def client(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    return app.test_client()


def test_no_sequence(client):
    r = client.get("/api/instruments/gc2/tray")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    body = r.get_json()
    cs = body.pop("chemstation")
    assert body == {"instrument_id": "gc2", "kind": None, "view": None, "qc_only": False,
                    "rack": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100}}
    # the live stage's source: the hub's ChemStation status, as /chemstation answers it
    same = client.get("/api/instruments/gc2/chemstation").get_json()
    assert cs["instrument_id"] == "gc2" and cs["state"] == same["state"] and set(cs) == set(same)


def test_the_draft(client, cshub):
    sequences.save_draft("gc2", runs=[{"name": "26-1183", "kind": "sample", "vial": None},
                                      {"name": "26-1184", "kind": "sample", "vial": None}],
                         method=None, by="test", db=cshub.db)
    body = client.get("/api/instruments/gc2/tray").get_json()
    assert body["kind"] == "draft"
    assert [r["vial"] for r in body["view"]["runs"]] == [3, 4]
    assert body["view"]["rack"]["tray_size"] == 100


def test_the_active_sequence_wins_over_the_draft(client, cshub):
    cshub.ready()
    sequences.save_draft("gc2", runs=[{"name": "26-1183", "kind": "sample", "vial": None}],
                         method=None, by="test", db=cshub.db)
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    body = client.get("/api/instruments/gc2/tray").get_json()
    assert body["kind"] == "active" and body["view"]["sequence"]["id"] == seq_id
    same = client.get(f"/api/sequences/{seq_id}").get_json()
    assert body["view"]["runs"] == same["runs"] and body["view"]["rack"] == same["rack"]


def test_the_tray_size_is_the_gcs_setting(client, cshub):
    import cs_store
    cs_store.cs_instrument.set_settings("gc2", dict(cs_settings.DEFAULTS, tray_size=50, cal_vial=50),
                                        db=cshub.db)
    assert client.get("/api/instruments/gc2/tray").get_json()["rack"]["tray_size"] == 50


def test_unknown_gc(client):
    r = client.get("/api/instruments/nope/tray")
    assert r.status_code == 404 and r.get_json()["error"]
