"""Shared builders for the ChemStation tests (not a test module)."""
from __future__ import annotations


def status(acq="STANDBY", mon=0, seq=0, cp="READY", method="DIESEL.M", data_file="",
           inst="GC2", meth_path=None, data_path=None, sample=None):
    """A status dict as poller.read_status returns it."""
    return {"cp_status": cp, "acq_status": acq, "method_on": mon, "sequence_on": seq,
            "meth_path": meth_path, "method": method, "data_path": data_path,
            "data_file": data_file, "sample": sample, "inst_name": inst}


from fakehub import HOLD  # noqa: E402
from gc_agent.chemstation.outbox import Outbox, RunStore  # noqa: E402
from gc_agent.chemstation.poller import read_status  # noqa: E402
from gc_agent.chemstation.runner import Runner  # noqa: E402
from gc_agent.chemstation.transport import DdeError  # noqa: E402
from gc_agent.client import HubClient  # noqa: E402
from gc_agent.ledger import Ledger  # noqa: E402


def run(run_id=417, vial=13, name="40329", kind="sample", method="DIESEL.M", data_file=None,
        inst="GC2"):
    return {"id": run_id, "vial": vial, "name": name, "kind": kind, "method": method,
            "data_file": data_file or "GC2_R%06d" % run_id, "instrument_name": inst}


def go(lease=None, expires=None, **kw):
    return {"decision": "go", "reason": "go", "run": run(**kw), "item": None,
            "lease": list(lease or []), "lease_expires_at": expires}


class Kit:
    """A Runner wired to a ledger, the fake hub and the fake ChemStation,
    stepped by hand (the bridge does this in production)."""

    def __init__(self, tmp_path, hub, clock, cs, consent=True, lan_url="", db_name="ledger.db"):
        self.hub, self.clock, self.cs = hub, clock, cs
        self.consent = consent
        self.busy_for = 0.0
        self.status = None
        self.ledger = Ledger(tmp_path / db_name)
        self.outbox = Outbox(self.ledger, clock=clock)
        self.runs = RunStore(self.ledger, clock=clock)
        self.client = HubClient(hub.url, hub.token, timeout=5, lan_url=lan_url)
        self.runner = Runner(self.outbox, self.runs, client_fn=lambda: self.client,
                             transport_fn=lambda: self.cs, consent_fn=lambda: self.consent,
                             block_fn=self.block, busy_for_fn=lambda: self.busy_for,
                             clock=clock, next_timeout=2)
        self.outbox.on_try = self.runner.note_try

    def block(self):
        st = self.status or {}
        return {"bridge": "ok" if self.status else "no-chemstation",
                "acq_status": st.get("acq_status"), "data_file": st.get("data_file"),
                "run": self.runner.run_block()}

    def poll(self):
        try:
            self.status = read_status(self.cs)
        except DdeError:
            self.status = None
        return self.status

    def step(self, n=1, dt=0.0):
        for _ in range(n):
            self.poll()
            self.runner.step(self.status)
            if dt:
                self.clock.advance(dt)

    def run_until(self, pred, dt=5.0, limit=2000):
        for _ in range(limit):
            if pred():
                return True
            self.step(dt=dt)
        return pred()

    def reports(self):
        return [(rid, b["state"]) for rid, b in self.hub.cs_run_reports]


def agent_root(tmp_path, hub, chemstation=None):
    """An agent root with agent.json (watch folder, fast polls)."""
    from gc_agent import config
    root = tmp_path / "root"
    (root / "watch").mkdir(parents=True)
    cfg = {"hub_url": hub.url, "token": hub.token, "watch_dir": str(root / "watch"),
           "stable_seconds": 0, "poll_seconds": 1}
    if chemstation is not None:
        cfg["chemstation"] = chemstation
    config.save(root / "agent.json", cfg)
    return root


def make_agent(root, clock, cs):
    from gc_agent.core import Agent
    return Agent(str(root), running_dir=str(root / "dev"), clock=clock,
                 cs_transport_factory=lambda service: cs, cs_threads=False)


def cycle(agent, clock, n, dt=5.0):
    """n turns of the main loop and the bridge, dt seconds apart."""
    for _ in range(n):
        agent.tick()
        if agent.bridge is not None:
            agent.bridge.step()
        clock.advance(dt)


def run_commands(cs):
    return [c.split('"')[1] for c in cs.executed_commands() if c.startswith("RunMethod")]
