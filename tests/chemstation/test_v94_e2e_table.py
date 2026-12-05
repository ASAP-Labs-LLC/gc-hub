"""v9.4 end to end, in one process: the hub's real routes (chemstation_api
on a Flask test client) and gate, the agent's table runner on the fake
ChemStation (its log read back by the real reader). DDE stays locked; the
GC is unlocked by the command line and the four recorded steps. A sequence
of Blank, AF26 and two samples starts as blocks: ChemStation's table holds
the Blank and the AF26 and stops by itself after the AF26; the hub's
verdict decides: a pass writes the two samples as the next block, a fail
starts nothing (nothing after the AF26 is injected)."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent.parent
for p in (TESTS / "agent", TESTS.parent / "agent"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

flask = pytest.importorskip("flask")

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: E402,F401

import chemstation_api  # noqa: E402
import cs_rules  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402
import run_setup  # noqa: E402
import sequences  # noqa: E402
import store  # noqa: E402
from fakes import fake_cmdline as fk  # noqa: E402
from gc_agent.chemstation import cmdline, corelog, logrules  # noqa: E402
from gc_agent.chemstation.outbox import Outbox  # noqa: E402
from gc_agent.chemstation.seqrunner import SeqRunner  # noqa: E402
from gc_agent.client import HubClient, HubResponse  # noqa: E402
from gc_agent.ledger import Ledger  # noqa: E402

BLOCK = dict(OK_BLOCK, service="log", cp_status=None, inst_name="D7096", detail=None,
             abort_supported=True, vial_supported=False, control_enabled=True, cmdline="ok",
             cmdline_detail=None, acq_status="PRERUN", sequence_on=0, method_on=0)


class FlaskClient(HubClient):
    """The agent's client over the hub's routes on a Flask test client."""

    def __init__(self, app, token):
        super().__init__("http://hub.test", token)
        self.app = app

    def _request(self, method, path, body=None, headers=None, timeout=None,
                 lan_on_unavailable=False):
        h = {"Authorization": "Bearer " + self.token}
        h.update(headers or {})
        r = self.app.test_client().open(path, method=method, data=body, headers=h)
        return HubResponse(r.status_code, r.get_data(), dict(r.headers))


class Clock:
    def __init__(self):
        self.t = datetime.now().timestamp()

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture
def world(cshub, monkeypatch, tmp_path):  # noqa: F811
    clock = Clock()
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)          # DDE: as shipped
    h = cshub
    h.save_settings("gc2", bridge_enabled=False, log_bridge=True, cs_inst_name="D7096")
    h.heartbeat("gc2", block=BLOCK)
    h.seed_limits()
    h.seed_pairing("gc2")
    cs_store.timeline.add_many("gc2", [
        {"agent_seq": 1, "seq": 1, "at": "2026-12-01 08:00:00", "kind": "state",
         "from_state": "PRERUN", "from": "PRERUN", "to_state": "RUN", "to": "RUN",
         "method": "SIMDISTB.M", "data_file": None, "detail": None},
        {"agent_seq": 2, "seq": 2, "at": "2026-12-01 08:12:00", "kind": "state",
         "from_state": "RUN", "from": "RUN", "to_state": "POSTRUN", "to": "POSTRUN",
         "method": "SIMDISTB.M", "data_file": None, "detail": None}],
        received_at=store.now_iso(), db=h.db)
    cs_store.inventory.replace("gc2", ["SIMDISTB.M"], seen_at=store.now_iso(), db=h.db)
    for step in (1, 2, 3, 4):              # done by the agent's reports (review fix 9)
        import cs_control
        kw = {"person": "Ana", "confirm": True} if step >= 3 else {}
        req = run_setup.run_step("gc2", step, by="Ryan", db=h.db, **kw)["request"]
        cs_control.report("gc2", req["id"], {"state": "accepted"}, db=h.db)
        cs_control.report("gc2", req["id"], {"state": "done", "detail": "ok"}, db=h.db)
    cs_store.cs_instrument.set_control("gc2", True, db=h.db)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (True, None)
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    app.register_blueprint(chemstation_api.bp)
    return World(h, FlaskClient(app, h.tokens["gc2"]), tmp_path, clock)


class World:
    def __init__(self, h, client, tmp_path, clock):
        self.h, self.client, self.clock = h, client, clock
        log = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.cs = fk.FakeCmdChemStation(clock, log_path=log,
                                        answers=(fk.CS_ANSWERS, str(tmp_path / "a")))
        self.cl = cmdline.CmdLine(fk.FakeWin32(self.cs), answers_dir=str(tmp_path / "a"),
                                  clock=clock, sleep=lambda s: None, consent_fn=lambda: True,
                                  cs_answers_dir=fk.CS_ANSWERS)
        ledger = Ledger(tmp_path / "ledger.db")
        self.outbox = Outbox(ledger, clock=clock)
        self.tail = corelog.LogTail(str(log))
        self.rules = logrules.Rules()
        self.rules.warm(self.tail.start(), now=datetime.fromtimestamp(clock()), t=clock())
        self.runner = SeqRunner(self.outbox, ledger, client_fn=lambda: client, cmd=self.cl,
                                consent_fn=lambda: True, block_fn=self.block,
                                inst_name_fn=lambda: "D7096", clock=clock)
        self.outbox.on_try = self.runner.note_try

    def block(self):
        st = self.rules.state
        b = dict(BLOCK, acq_status=st.acq_status, sequence_on=st.sequence_on)
        b["run"] = self.runner.run_block() if hasattr(self, "runner") else None
        return b

    def step(self, n=1, dt=5.0):
        for _ in range(n):
            self.clock.advance(dt)
            self.cs.tick()
            events = self.rules.feed(self.tail.poll(), t=self.clock())
            self.h.heartbeat("gc2", block=self.block())
            self.runner.step(self.rules.state, events)
            if self.outbox.pending():
                self.outbox.deliver(self.client)

    def until(self, pred, limit=2000):
        for _ in range(limit):
            if pred():
                return True
            self.step()
        return pred()

    def runs(self, seq_id):
        return {r["name"] if r["kind"] != "sample" else r["name"]: r["state"]
                for r in cs_store.runs.list_for(seq_id, db=self.h.db)}


def _start(w):
    rows = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
            {"name": "26-1183", "kind": "sample"}, {"name": "26-1184", "kind": "sample"}]
    sequences.save_draft("gc2", runs=rows, method="SIMDISTB.M", by="Ryan", db=w.h.db)
    v = sequences.start("gc2", by="Ryan", db=w.h.db)
    w.runner.set_sequence(v["id"] if "id" in v else v["sequence"]["id"], state="starting")
    return w.runner.seq_id


def _verdict(w, seq_id, outcome):
    qc = next(r for r in cs_store.runs.list_for(seq_id, db=w.h.db) if r["kind"] == "qc")
    sid = w.h.final_sample("gc2", "AF26", "2026-12-04 10:20:00")
    cs_store.runs.update(qc["id"], sample_id=sid, db=w.h.db)
    cs_store.verdicts.add(sample_id=sid, revision=1, instrument_id="gc2", run_id=qc["id"],
                          qc_name="AF26", injection_dt="2026-12-04 10:20:00", at=utcnow(),
                          outcome=outcome, reason=None, cuts=[], limits={}, first=True,
                          db=w.h.db)


def _runseqs(w):
    return [t for t in w.cs.typed if t == "RunSequence"]


def test_blocks_end_at_the_qc_and_a_pass_starts_the_next(world):
    w = world
    seq_id = _start(w)
    w.step(3)
    assert [r["SampleName"] for r in w.cs.table] == ["Blank", "AF26"]
    assert _runseqs(w) == ["RunSequence"]
    assert w.until(lambda: w.runs(seq_id)["AF26"] == "ended" and w.cs.seq_on == 0)
    assert len(w.cs.injections) == 2 and w.runs(seq_id)["26-1183"] == "waiting"
    w.step(30)
    assert _runseqs(w) == ["RunSequence"]                    # no verdict yet: held
    _verdict(w, seq_id, "pass")
    assert w.until(lambda: len(_runseqs(w)) == 2)
    assert [r["SampleName"] for r in w.cs.table] == ["26-1183", "26-1184"]
    assert w.until(lambda: cs_store.sequences.get(seq_id, db=w.h.db)["state"] == "finished")
    assert len(w.cs.injections) == 4
    assert set(w.runs(seq_id).values()) == {"ended"}
    assert not any(t in ("PauseSequence", "ResumeSequence") for t in w.cs.typed)


def test_a_failed_qc_starts_nothing_more(world):
    w = world
    seq_id = _start(w)
    assert w.until(lambda: w.runs(seq_id)["AF26"] == "ended" and w.cs.seq_on == 0)
    _verdict(w, seq_id, "fail")
    w.step(200)
    assert len(w.cs.injections) == 2 and _runseqs(w) == ["RunSequence"]
    assert w.runs(seq_id)["26-1183"] == "waiting"
