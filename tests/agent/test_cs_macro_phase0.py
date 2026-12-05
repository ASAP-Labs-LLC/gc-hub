"""v9.5 (spec §28): phase 0's four steps (``phase0.Phase0``, the hub's
control requests) run unchanged over ``MacroLink`` and the REAL
``gchub.mac`` (``fakes/macro_interp``) against the v9.4 fake ChemStation:
read the table, write and read back the test table (the lab's table kept
first, beside the mailbox), run it (ChemStation stops by itself after vial
2), run it again and StopMethod during the blank, and put the lab's table
back. In DIRECT and in CP mode.

One guard is new: the macro never runs a line with ``:``, so a lab's table
holding such a value is refused when it would be kept (never half put back),
and a put-back is checked in full before its first DelTabRow."""
from __future__ import annotations

import json
import os
from datetime import datetime

import pytest

from fakes import fake_cmdline as fk
from fakes.macro_interp import MacroChemStation
from gc_agent.chemstation import cmdbuild as cb
from gc_agent.chemstation import cmdline, corelog, logrules, macroinstall as mi
from gc_agent.chemstation import macrolink as ml, phase0, seqtable
from gc_agent.chemstation.outbox import Outbox
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger

AGENT = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent"
BOX = AGENT + "\\cs-mailbox"


class Kit:
    def __init__(self, tmp_path, hub, clock, mode="direct", rows=None):
        self.hub, self.clock = hub, clock
        self.consent, self.busy = True, False
        self.agent = tmp_path / "gc-agent"
        self.box = self.agent / "cs-mailbox"
        self.box.mkdir(parents=True)
        log = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.cs = fk.FakeCmdChemStation(clock, log_path=log, rows=rows or [
            {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
            {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB"}])
        self.mac = MacroChemStation(self.cs, clock, {AGENT: str(self.agent)})
        (self.agent / "gchub-probe.mac").write_bytes(
            mi.render_macro(BOX, kind="probe", max_minutes=0, version="9.5.0"))
        self.link = ml.MacroLink(str(self.box), consent_fn=lambda: self.consent, clock=clock,
                                 sleep=self.mac.advance, mode=mode)
        self.outbox = Outbox(Ledger(tmp_path / "ledger.db"), clock=clock)
        self.client = HubClient(hub.url, hub.token, timeout=5)
        self.tail = corelog.LogTail(str(log))
        self.rules = logrules.Rules()
        self.rules.warm(self.tail.start(), now=datetime.fromtimestamp(clock()), t=clock())
        self.p0 = phase0.Phase0(self.link, self.outbox, client_fn=lambda: self.client,
                                consent_fn=lambda: self.consent, block_fn=lambda: {},
                                busy_fn=lambda: self.busy, inst_name_fn=lambda: "D7096",
                                clock=clock)
        self.mac.paste('Macro "%s\\gchub-probe.mac", go' % AGENT)
        self.mac.advance(0.5)

    def req(self, op, rid="csr_1", **args):
        if op != "read-table":
            args.setdefault("inst_name", "D7096")
        out = self.p0.handle({"id": rid, "op": op, "args": args, "issued_by": "Ryan"},
                             self.rules.state)
        self.deliver()
        return out

    def step(self, n=1, dt=2.0):
        for _ in range(n):
            self.mac.advance(dt, step=0.5)
            self.rules.feed(self.tail.poll(), t=self.clock())
            self.p0.step(self.rules.state)
            self.deliver()

    def deliver(self):
        if self.outbox.pending():
            self.outbox.deliver(self.client)

    def final(self, rid="csr_1"):
        bodies = [b for r, b in self.hub.cs_control_reports if r == rid and b["state"] != "accepted"]
        return bodies[-1] if bodies else None


@pytest.fixture(params=["direct", "cp"])
def kit(request, tmp_path, hub, clock):
    return Kit(tmp_path, hub, clock, mode=request.param)


def test_the_four_steps_over_the_macro(kit):
    lab = [dict(r) for r in kit.cs.table]
    assert kit.req("read-table") == "done"
    f = kit.final()
    assert "2 rows" in f["detail"] and f["result"]["rows"][1]["SampleName"] == "42100"

    assert kit.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M") == "done"
    assert [(r["Vial"], r["SampleName"]) for r in kit.cs.table] == [(1, "Blank"), (2, "AF26")]
    kept = sorted(os.listdir(str(kit.agent / "cs-table-backups")))
    assert len(kept) == 1                                  # in the agent's folder, beside the mailbox

    assert kit.req("run-test", rid="csr_3", qc_name="AF26") == "sent"
    for _ in range(1200):
        kit.step()
        if kit.final("csr_3"):
            break
    f = kit.final("csr_3")
    assert f["state"] == "done", f
    assert [i[1] for i in kit.cs.injections] == [1, 2] and kit.cs.seq_on == 0

    assert kit.req("abort-test", rid="csr_4", qc_name="AF26") == "sent"
    for _ in range(1200):
        kit.step()
        if kit.final("csr_4"):
            break
    f = kit.final("csr_4")
    assert f["state"] == "done", f
    assert [i[1] for i in kit.cs.injections] == [1, 2, 1]          # vial 2 never ran again
    assert f["result"]["restored"] is True
    assert [{k: r[k] for k in lab[0]} for r in kit.cs.table] == lab
    assert not any(cp.errors for cp in kit.mac.cps.values())


def test_a_lab_table_with_a_value_the_macro_wont_carry_is_never_kept(tmp_path, hub, clock):
    k = Kit(tmp_path, hub, clock, rows=[
        {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "Comment": "run at 12:30"}])
    assert k.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M") == "failed"
    assert "couldn't put back" in k.final("csr_2")["error"]
    assert k.cs.table[0]["Comment"] == "run at 12:30" and len(k.cs.table) == 1
    assert not os.path.isdir(str(k.agent / "cs-table-backups")) or not os.listdir(
        str(k.agent / "cs-table-backups"))


def test_a_put_back_the_macro_cant_finish_is_refused_before_anything_is_deleted(tmp_path, hub,
                                                                                  clock):
    k = Kit(tmp_path, hub, clock)
    # a table kept earlier through v9.4's command line, which took a ':'
    k.req("write-test-table", rid="csr_2", qc_name="AF26", method="SIMDISTB.M")
    path = phase0.backup_path(k.link)
    kept = json.load(open(path))
    kept["rows"][0]["SampleName"] = "12:30 blank"
    json.dump(kept, open(path, "w"))
    before = [dict(r) for r in k.cs.table]
    assert k.req("restore-table", rid="csr_5") == "failed"
    assert "couldn't put back" in k.final("csr_5")["error"] or ":" in k.final("csr_5")["error"]
    assert k.cs.table == before                           # nothing deleted, nothing written


def test_the_command_line_still_keeps_a_colon(tmp_path, clock):
    """v9.4's transport is unchanged: it types a ':' in a quoted text."""
    cs = fk.FakeCmdChemStation(clock, rows=[
        {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "Comment": "12:30"}],
        answers=(fk.CS_ANSWERS, str(tmp_path / "a")))
    cl = cmdline.CmdLine(fk.FakeWin32(cs), answers_dir=str(tmp_path / "a"), clock=clock,
                         sleep=clock.advance, consent_fn=lambda: True, cs_answers_dir=fk.CS_ANSWERS)
    assert "kept" in phase0.keep_lab_table(cl, "AF26", "D7096")


def test_a_refused_step_says_the_macro_isnt_running(tmp_path, hub, clock):
    k = Kit(tmp_path, hub, clock)
    (k.box / "stop.txt").write_text("x")
    k.mac.advance(3)
    assert k.req("read-table") == "refused"
    err = k.final()["error"]
    assert err.startswith("the GC Hub macro isn't running in ChemStation (it stopped: the stop file")
    assert "remote control" not in err
