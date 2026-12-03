"""v9 end to end: a booted hub, a real agent (core.Agent with its bridge and
control threads) on the fake ChemStation, a LEM stub whose AF26 limits no
result can meet, and a sequence of Blank, AF26 and two samples. The AF26
fails: the hub holds before the first sample, turns on QC only, pauses the
sequence and queues one urgent alert with no Lab ID in it. Nothing after the
AF26 is injected (the fake's own record of every run, not the hub's).

v9.0.1: the bridge lock is lifted here (hub and agent, test-only) so this
keeps covering the remote-control path for when a later release unlocks it;
the lock itself is tested in test_bridge_lock.py and tests/agent/test_cs_lock.py."""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent.parent
ROOT = TESTS.parent
for p in (TESTS, TESTS / "ingest", TESTS / "pipeline", ROOT / "agent"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

import cdf_fixtures  # noqa: E402
import corrections  # noqa: E402
import cs_rules  # noqa: E402
import cs_settings  # noqa: E402
import cs_store  # noqa: E402
import instruments  # noqa: E402
import qc_check  # noqa: E402
import store  # noqa: E402
from bootapp import (TEST_USER, booted, get, post, setup_admin, sign_in,  # noqa: E402
                     unlocked_bridge_cmd, wait_for)
from ingest_helpers import prepared  # noqa: E402
from test_lem_machines import Stub  # noqa: E402
from fakes.fake_chemstation import FakeChemStation, Timing  # noqa: E402
from gc_agent import core  # noqa: E402
from gc_agent.chemstation import ops  # noqa: E402
from gc_agent.chemstation import rules as agent_rules  # noqa: E402

UID = "3afa991a66e9"                       # LEM's "Agilent GC 2" (the real fixture)
FIXTURE = TESTS / "fixtures" / "chemstation" / "lem_machines_2026-12-01.json"
AF26_LIMITS = (0.0, 1.0)      # plan Step 4: (-1000.0, 1000.0), a sure pass, must make this fail


class LiveClock:
    """Real time plus an offset: the fake ChemStation moves time on with
    ``advance`` (a method load takes 5 s), the agent reads the same clock."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.time() + self.offset

    def advance(self, dt):
        self.offset += dt


def _lem_body() -> dict:
    """The real fixture with every AF26 limit of GC 2 at 0–1 °C: a sure fail."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for m in data["machines"]:
        if m["machine_uid"] == UID:
            for spec in m["effective_specs"]:
                spec["low"], spec["high"] = AF26_LIMITS
                spec["correction"] = 0.0
    return data


def _seed(hub, lem_body):
    """What only time or a person could give (lane H note 12): items 7 and 9
    ticked, one run start and end in the timeline (item 3's other half), every
    LEM target test matched once (item 5), and the hub's switch on. Items 1,
    2, 3's status, 5's limits and 8 come from the real agent and the LEM stub.
    Also what an admin sets up once: gc1's correction factors (so its results
    become final), ChemStation's method DIESEL.M mapped to D2887, and the
    bridge settings (the hub's cs_config wins over agent.json's).

    The timeline rows use agent seqs 0-4 (cs_store refuses a negative seq):
    the agent's own events, from 1 up, collide with different events there,
    so the hub gives them a new epoch after these (``cs_status._epoch``)."""
    db = hub.db
    store.instruments.upsert({"id": "gc1", "lem_machine_uid": UID, "method_map": json.dumps(
        dict(instruments.DEFAULT_METHOD_MAP, **{"DIESEL.M": "D2887"}))}, db=db)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            store.corrections.set_all(conn, "gc1", corrections.seed_from_file(str(hub.corrections)),
                                      by="test", reason="e2e seed")
    cs_store.cs_instrument.set_settings("gc1", {
        "bridge_enabled": True, "dde_service": "FAKE", "cs_inst_name": "GC2",
        "default_method": "DIESEL.M", "cal_name": "D2887 CAL"}, db=db)
    for item in (7, 9):
        cs_store.checklist.set("gc1", item, done=True, by="test", at=store.now_iso(), db=db)
    t0 = datetime.now() - timedelta(days=2)

    def at(dt):
        return (t0 + dt).strftime("%Y-%m-%dT%H:%M:%S")

    cs_store.timeline.add_many("gc1", [
        {"seq": 0, "at": at(timedelta()), "kind": "pre-run", "from": "STANDBY", "to": "PRERUN"},
        {"seq": 1, "at": at(timedelta(seconds=40)), "kind": "state", "from": "PRERUN", "to": "RUN"},
        {"seq": 2, "at": at(timedelta(minutes=12)), "kind": "state", "from": "RUN", "to": "POSTRUN"},
        {"seq": 3, "at": at(timedelta(minutes=12)), "kind": "post-run", "from": "RUN",
         "to": "POSTRUN"},
        {"seq": 4, "at": at(timedelta(minutes=13)), "kind": "state", "from": "POSTRUN",
         "to": "STANDBY"}], received_at=store.now_iso(), db=db)
    machine = next(m for m in lem_body["machines"] if m["machine_uid"] == UID)
    matched = {t["test"]: {"at": store.now_iso(), "form": "corrected",
                           "column": cs_settings.default_qc_column(t["test"])}
               for t in machine["qc_targets"]}
    assert all(r["column"] for r in matched.values())
    store.settings_kv.set(qc_check.PAIRING_KEY.format(iid="gc1"), json.dumps(matched), db=db)
    cs_store.cs_instrument.set_control("gc1", True, db=db)


def _write_cdfs(fake, clock, watch: Path, written: set):
    """When the fake's run of a vial has ended, ChemStation's ANDI export
    lands in the watch folder as <data file>.CDF."""
    for r in list(fake.runs):
        if not r.get("started") or r.get("external") or r["data_file"] in written:
            continue
        if clock() < r["t0"] + r["timing"].total:
            continue
        path = watch / f"{r['data_file']}.CDF"
        injected = datetime.now() - timedelta(seconds=5)
        if r["sample"] == "Blank":
            cdf_fixtures.blank_cdf(path, injected=injected, name="Blank", method_name=r["method"])
        else:
            cdf_fixtures.sample_cdf(path, name=r["sample"], injected=injected,
                                    method_name=r["method"])
        written.add(r["data_file"])


@pytest.fixture()
def lem():
    s = Stub()
    yield s
    s.close()


def test_a_failed_qc_holds_the_samples_pauses_and_alerts(tmp_path, lem, monkeypatch):
    lem.body = _lem_body()
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", False)     # see the module docstring
    monkeypatch.setattr(agent_rules, "BRIDGE_LOCKED", False)
    hub = prepared(tmp_path)                                  # tmp/data: gc1 calibrated, tokens
    _seed(hub, lem.body)
    monkeypatch.setattr(ops, "VIAL_VARIABLE", "TESTVIAL")     # lane A's phase-0 stand-ins
    monkeypatch.setattr(ops, "ABORT_COMMAND", "TESTABORT")

    with booted(tmp_path, extra_env={"LEM_URL": lem.url},
                cmd=unlocked_bridge_cmd()) as (port, _proc, data_dir, _home):
        sign_in(port, data_dir, TEST_USER)                    # booted(cmd=) leaves it to us
        pw = setup_admin(port, data_dir)
        db = data_dir / store.DB_FILENAME

        root = tmp_path / "agent"
        watch, methods = root / "watch", root / "methods"
        (methods / "DIESEL.M").mkdir(parents=True)
        watch.mkdir(parents=True)
        (root / "agent.json").write_text(json.dumps({
            "hub_url": f"http://127.0.0.1:{port}", "token": hub.tokens["gc1"],
            "watch_dir": str(watch), "poll_seconds": 1, "stable_seconds": 0,
            "chemstation": {"enabled": True, "instrument": 1, "dde_service": "FAKE",
                            "control_enabled": True, "poll_seconds": 1}}), encoding="utf-8")
        clock = LiveClock()
        fake = FakeChemStation(clock, inst_name="GC2", method="DIESEL.M",
                               meth_path=str(methods), data_path=str(watch),
                               timing=Timing(prerun=1, injecting=1, run=3, postrun=1, cooldown=2))
        monkeypatch.setenv("GC_AGENT_HEARTBEAT_SECONDS", "1")
        monkeypatch.setenv("GC_AGENT_FAST_POLL", "1")
        agent = core.Agent(str(root), running_dir=str(root / "dev"), clock=clock,
                           cs_transport_factory=lambda service: fake, cs_threads=True)
        stop = threading.Event()
        t = threading.Thread(target=agent.run, args=(stop,), daemon=True)
        t.start()
        written: set = set()
        try:
            assert wait_for(lambda: (cs_store.agent_cs.get("gc1", db=db)[0] or {}).get("bridge") == "ok", 60)
            assert wait_for(lambda: "DIESEL.M" in cs_store.inventory.names("gc1", db=db), 60)

            code, body = post(port, "/api/admin/instruments/gc1/draft", {
                "password": pw, "method": "DIESEL.M",
                "runs": [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
                         {"name": "26-1183", "kind": "sample"}, {"name": "26-1184", "kind": "sample"}]})
            assert code == 200, body
            code, body = post(port, "/api/admin/instruments/gc1/draft/start", {"password": pw})
            assert code == 200, body
            seq_id = body["sequence"]["id"]

            def held():
                _write_cdfs(fake, clock, watch, written)
                c, v = get(port, f"/api/sequences/{seq_id}")
                return c == 200 and v["sequence"]["state"] == "paused" and v["gate"]["reason"] == "paused"
            assert wait_for(held, 240, interval=0.5)

            c, v = get(port, f"/api/sequences/{seq_id}")
            states = {r["name"]: r["state"] for r in v["runs"]}
            assert states == {"Blank": "ended", "AF26": "ended", "26-1183": "waiting", "26-1184": "waiting"}
            assert v["sequence"]["pause_reason"] == "qc-failed"
            assert [r["sample"] for r in fake.runs] == ["Blank", "AF26"]     # nothing after the QC

            inst = cs_store.cs_instrument.get("gc1", db=db)
            assert inst["qc_only"] and inst["qc_only"]["by"] == "QC check"
            with store.connection(db) as conn:
                alerts = [dict(r) for r in conn.execute("SELECT * FROM alert_outbox")]
            failed = [a for a in alerts if a["event"] == "qc-failed"]
            assert len(failed) == 1 and failed[0]["priority"] == "urgent"
            for a in alerts:
                assert "26-118" not in a["title"] + a["body"]

            # resuming does not let a customer sample through while QC only is on
            code, _ = post(port, f"/api/admin/sequences/{seq_id}/resume", {"password": pw})
            assert code == 200
            time.sleep(8)
            c, v = get(port, f"/api/sequences/{seq_id}")
            assert v["gate"]["reason"] == "qc-only"
            assert [r["sample"] for r in fake.runs] == ["Blank", "AF26"]
        finally:
            stop.set()
            t.join(30)
