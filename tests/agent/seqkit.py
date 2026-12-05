"""The v9.4 table runner's test kit (not a test module): a SeqRunner wired to
a ledger, the fake hub, the command-line transport over the fake
ChemStation, and ChemStation's log read back through the real reader
(corelog.LogTail + logrules.Rules), stepped by hand on the test clock."""
from __future__ import annotations

from datetime import datetime

from fakes import fake_cmdline as fk
from fakehub import HOLD
from gc_agent.chemstation import cmdline, corelog, logrules
from gc_agent.chemstation.outbox import Outbox
from gc_agent.chemstation.seqrunner import SeqRunner
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger


def run(rid, vial, name, kind="sample", method="D2887.M", inst="D7096"):
    return {"id": rid, "vial": vial, "name": name, "kind": kind, "method": method,
            "data_file": "GC2_R%06d" % rid, "instrument_name": inst}


BLANK, QC, S1, S2 = run(1, 1, "Blank", "blank"), run(2, 2, "AF26", "qc"), run(3, 3, "26-1183"), \
    run(4, 4, "26-1184")


def go(first, table=(), **kw):
    body = {"decision": "go", "reason": "go", "run": first, "item": None, "lease": [],
            "lease_expires_at": None, "table": list(table)}
    body.update(kw)
    return body


def hold(reason="waiting-qc"):
    return dict(HOLD, reason=reason)


STOP = {"decision": "stop", "reason": "stopped", "run": None, "item": None, "lease": [],
        "lease_expires_at": None}


class TableKit:
    def __init__(self, tmp_path, hub, clock, consent=True, db_name="ledger.db", cs=None):
        self.hub, self.clock = hub, clock
        self.consent = consent
        self.log_path = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.answers = tmp_path / "answers"
        self.cs = cs or fk.FakeCmdChemStation(clock, log_path=self.log_path,
                                              answers=(fk.CS_ANSWERS, str(self.answers)))
        self.win = fk.FakeWin32(self.cs)
        self.cl = cmdline.CmdLine(self.win, answers_dir=str(self.answers), clock=clock,
                                  sleep=lambda s: None, consent_fn=lambda: self.consent,
                                  cs_answers_dir=fk.CS_ANSWERS)
        self.ledger = Ledger(tmp_path / db_name)
        self.outbox = Outbox(self.ledger, clock=clock)
        self.client = HubClient(hub.url, hub.token, timeout=5)
        self.tail = corelog.LogTail(str(self.log_path))
        self.rules = logrules.Rules()
        self.rules.warm(self.tail.start(), now=datetime.fromtimestamp(clock()), t=clock())
        self.runner = self.make_runner()

    def make_runner(self):
        r = SeqRunner(self.outbox, self.ledger, client_fn=lambda: self.client, cmd=self.cl,
                      consent_fn=lambda: self.consent, block_fn=self.block,
                      inst_name_fn=lambda: "D7096", clock=self.clock, next_timeout=2)
        self.outbox.on_try = r.note_try
        return r

    def block(self):
        st = self.rules.state
        return {"bridge": "ok", "service": "log", "acq_status": st.acq_status,
                "sequence_on": st.sequence_on, "run": self.runner.run_block()
                if hasattr(self, "runner") else None}

    def step(self, n=1, dt=5.0):
        for _ in range(n):
            self.clock.advance(dt)
            self.cs.tick()
            events = self.rules.feed(self.tail.poll(), t=self.clock())
            events.extend(self.rules.tick(datetime.fromtimestamp(self.clock()), t=self.clock()))
            self.runner.step(self.rules.state, events)
            if self.outbox.pending():
                self.outbox.deliver(self.client)

    def run_until(self, pred, dt=5.0, limit=3000):
        for _ in range(limit):
            if pred():
                return True
            self.step(dt=dt)
        return pred()

    def reports(self):
        return [(rid, b["state"]) for rid, b in self.hub.cs_run_reports]

    def typed(self, prefix=""):
        return [t for t in self.cs.typed if t.startswith(prefix) and not t.startswith(
            ("Open ", "Print #", "Close #"))]
