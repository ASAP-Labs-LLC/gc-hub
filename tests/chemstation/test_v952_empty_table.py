"""v9.5.2: the hub's side of "Empty ChemStation's table (a copy is kept)".

A run refused because someone's table is in ChemStation: the hub says it as the
rule ("… still holds a sequence the hub didn't write (60 rows: Blank, the QC sample,
42100 …). The hub never writes over it."), keeps what the table holds, and offers to
empty it (admin; the confirmation names the rows and whether a sequence is on). Once
the GC's PC has kept a copy and emptied it, the hub records who and resumes the
sequence (the refused run tried again). "Put that table back" sends the copy back."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

import cs_control
import cs_store
import cs_table
import sequences
import store

TABLE = {"count": 60, "first": ["Blank", "AF26", "42100"], "seq_on": False}
SHOWN = {"count": 60, "first": ["Blank", "the QC sample", "42100"]}   # as the page shows it


def _cs_name(cshub):
    import cs_status
    return cs_status.cs_name(cs_store.cs_instrument.get("gc2", db=cshub.db))


def _refused(cshub, table=TABLE):
    cshub.ready()
    rows = [{"name": "Blank", "kind": "blank", "vial": 1},
            {"name": "26-1183", "kind": "sample", "vial": 3},
            {"name": "AF26", "kind": "qc", "vial": 2}]
    seq_id, ids = make_sequence(cshub.db, rows)
    go = sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]
    df = go["run"]["data_file"]
    body = {"state": "refused", "data_file": df, "table": table,
            "error": "ChemStation's sequence table still holds a sequence the hub didn't write: "
                     "the hub never writes over it. Empty it from the hub (a copy is kept) or "
                     "at the PC, then resume; nothing was written"}
    assert sequences.report_run("gc2", ids[0], body, db=cshub.db)[0] == 200
    return seq_id, ids


def test_the_refusal_is_said_as_the_rule_with_what_the_table_holds(cshub):   # noqa: F811
    seq_id, ids = _refused(cshub)
    run = cs_store.runs.get(ids[0], db=cshub.db)
    assert run["state_detail"] == (
        "ChemStation's sequence table still holds a sequence the hub didn't write "
        "(60 rows: Blank, the QC sample, 42100 …). The hub never writes over it.")
    assert "AF26" not in run["state_detail"] and "error" not in run["state_detail"].lower()
    offer = sequences.view(seq_id, db=cshub.db)["lab_table"]
    assert offer["count"] == 60 and offer["first"] == ["Blank", "the QC sample", "42100"]
    assert offer["seq_on"] is False and offer["run_id"] == ids[0]


def test_emptying_asks_the_gc_pc_with_the_rows_it_was_shown(cshub):   # noqa: F811
    _refused(cshub)
    req = cs_table.empty("gc2", by="Ryan", expect=SHOWN, db=cshub.db)
    assert req["op"] == "empty-table"
    assert req["args"] == {"inst_name": _cs_name(cshub), "count": 60,
                           "first": ["Blank", "AF26", "42100"]}


def test_emptying_refuses_a_table_it_never_showed(cshub):   # noqa: F811
    _refused(cshub)
    with pytest.raises(cs_table.Refused):
        cs_table.empty("gc2", by="Ryan", expect={"count": 59}, db=cshub.db)
    with pytest.raises(cs_table.Refused):                    # the review: the first rows too
        cs_table.empty("gc2", by="Ryan", expect={"count": 60, "first": ["Blank", "x", "42100"]},
                       db=cshub.db)
    cshub_db = cshub.db
    store.settings_kv.set(cs_table.KV_TABLE.format(iid="gc2"), "", db=cshub_db)
    with pytest.raises(cs_table.Refused):
        cs_table.empty("gc2", by="Ryan", expect=SHOWN, db=cshub_db)


def test_once_emptied_it_records_who_and_resumes_the_sequence(cshub):   # noqa: F811
    seq_id, ids = _refused(cshub)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    req = cs_table.empty("gc2", by="Ryan", expect=SHOWN, db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    cs_control.report("gc2", req["id"], {
        "state": "done", "detail": "Emptied ChemStation's table (60 rows); a copy is kept.",
        "result": {"emptied": True, "rows": 60, "first": ["Blank", "AF26", "42100"],
                   "kept": "emptied-table-20261207-173500.json"}}, db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] in ("starting", "running")
    assert cs_store.runs.get(ids[0], db=cshub.db)["state"] == "waiting"
    v = sequences.view(seq_id, db=cshub.db)
    assert v["lab_table"] is None
    assert v["table_copy"]["rows"] == 60 and v["table_copy"]["by"] == "Ryan"
    kinds = [e["kind"] for e in store.instrument_events.list("gc2", db=cshub.db)]
    assert "cs_table_emptied" in kinds


def test_the_copy_can_be_put_back(cshub):   # noqa: F811
    seq_id, _ids = _refused(cshub)
    req = cs_table.empty("gc2", by="Ryan", expect=SHOWN, db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "done", "detail": "x", "result": {
        "emptied": True, "rows": 60, "first": ["Blank"], "kept": "k.json"}}, db=cshub.db)
    back = cs_table.put_back("gc2", by="Ryan", db=cshub.db)
    assert back["op"] == "put-table-back" and back["args"] == {"inst_name": _cs_name(cshub)}
    cs_control.report("gc2", back["id"], {"state": "done", "detail": "Put back: 60 rows.",
                                          "result": {"restored": True, "rows": 60}}, db=cshub.db)
    assert sequences.view(seq_id, db=cshub.db)["table_copy"] is None
    with pytest.raises(cs_table.Refused):
        cs_table.put_back("gc2", by="Ryan", db=cshub.db)


def test_a_failed_empty_keeps_the_offer(cshub):   # noqa: F811
    seq_id, _ids = _refused(cshub)
    req = cs_table.empty("gc2", by="Ryan", expect=SHOWN, db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "refused", "error": "a window is open"},
                      db=cshub.db)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["lab_table"]["count"] == 60 and v["table_copy"] is None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"


def test_a_failed_empty_with_a_copy_kept_still_offers_it_back(cshub):   # noqa: F811
    """The review, SHOULD 6: the agent restarted in it, after the copy was written."""
    seq_id, _ids = _refused(cshub)
    req = cs_table.empty("gc2", by="Ryan", expect=SHOWN, db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "failed", "error": "the agent restarted",
                                         "result": {"kept": "emptied-table-1.json"}}, db=cshub.db)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["table_copy"]["kept"] == "emptied-table-1.json" and v["lab_table"]["count"] == 60


def test_the_routes_need_the_gcs_name_typed(cshub, monkeypatch):   # noqa: F811
    import flask
    import sequences_api
    from lane_h_helpers import set_admin_password
    _refused(cshub)
    pw = set_admin_password(cshub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    c = app.test_client()
    path = "/api/admin/instruments/gc2/chemstation/empty-table"
    r = c.post(path, json={"expect": SHOWN, "password": pw})
    assert r.status_code == 409 and "Type the GC's name" in r.get_json()["error"]
    r = c.post(path, json={"expect": SHOWN, "password": pw, "confirm": "gc-2"})
    assert r.status_code == 200 and r.get_json()["request"]["op"] == "empty-table"
    r = c.post("/api/admin/instruments/gc2/chemstation/put-table-back", json={"password": pw})
    assert r.status_code == 409
