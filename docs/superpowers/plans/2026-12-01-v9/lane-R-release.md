# Lane R: Release — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §8 checklist first. Needs every other lane merged into `feat/chemstation-bridge`.

## Contract notes

- **The end-to-end test uses lane A's seam as written:** `core.Agent(root, running_dir, clock, cs_transport_factory=..., cs_threads=True)`, `tests/fakes/fake_chemstation.FakeChemStation(clock, inst_name=, method=, meth_path=, data_path=, timing=Timing(...))` and its `runs` list, and lane A's phase-0 stand-ins (`ops.VIAL_VARIABLE = "TESTVIAL"`, `ops.ABORT_COMMAND = "TESTABORT"`, the fake's defaults). The fake moves time with `clock.advance`, so the test gives both the agent and the fake one `LiveClock` (real time plus an offset).
- **It seeds what only time or a person could give** (lane H note 12): items 7 and 9 ticked, the switch on, one run start and end in the timeline (agent sequence numbers −5…−1, so the agent's own events, from 1 up, are newer), and `qc_check.PAIRING_KEY` with every LEM target test matched. Items 1, 2, 3 (its status half), 5 and 8 come from the real agent and the LEM stub.
- **The instrument is gc1** (`tests/ingest/ingest_helpers.prepared`: calibrated from the synthetic ladder, live since 2020), so the AF26 CDF is processed to a final result and judged.
- **Rollback mid-sequence** is covered by lane A's `tests/agent/test_cs_compat.py::test_a_hub_rolled_back_mid_sequence_stops_after_the_current_run`; this lane adds no copy of it.
- **Tagging is outward-facing:** pushing `v9.0.0` deploys to ASAPSV1 (the updater stages it; gc waits for a person to press Restart). Task R6 asks Ryan before pushing `main` or the tag.

## Files

- Create: `tests/chemstation/test_e2e_sequence.py`, `docs/release-notes/v9.0.0.md`
- Modify: `DEPLOY.md` (new section "ChemStation bridge and sequences (v9.0)"), `CLAUDE.md` (Architecture: the v9 modules; Tests: the fake ChemStation), `RELEASING.md` (§2 table: one MAJOR example row), `tests/README.md` (the new test folders)

### Task R1: End-to-end: a booted hub, a real agent, the fake ChemStation

**Files:**
- Test: `tests/chemstation/test_e2e_sequence.py`

- [ ] **Step 1: Confirm the seams are merged**

Run: `grep -n "cs_transport_factory=None, cs_threads=True" agent/gc_agent/core.py; grep -n "^class FakeChemStation\|^class Timing" tests/fakes/fake_chemstation.py; grep -n "^PAIRING_KEY" qc_check.py`
Expected: one line each (four lines). A missing one means a lane is not merged: stop and merge it first.

- [ ] **Step 2: Write the test**

```python
"""v9 end to end: a booted hub, a real agent (core.Agent with its bridge and
control threads) on the fake ChemStation, a LEM stub whose AF26 limits no
result can meet, and a sequence of Blank, AF26 and two samples. The AF26
fails: the hub holds before the first sample, turns on QC only, pauses the
sequence and queues one urgent alert with no Lab ID in it. Nothing after the
AF26 is injected."""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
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
import cs_store  # noqa: E402
import qc_check  # noqa: E402
import store  # noqa: E402
from bootapp import booted, get, post, setup_admin, wait_for  # noqa: E402
from ingest_helpers import prepared  # noqa: E402
from test_lem_machines import Stub  # noqa: E402
from fakes.fake_chemstation import FakeChemStation, Timing  # noqa: E402
from gc_agent import core  # noqa: E402
from gc_agent.chemstation import ops  # noqa: E402

UID = "3afa991a66e9"                       # LEM's "Agilent GC 2" (the real fixture)
FIXTURE = TESTS / "fixtures" / "chemstation" / "lem_machines_2026-12-01.json"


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
                spec["low"], spec["high"], spec["correction"] = 0.0, 1.0, 0.0
    return data


def _seed(db, lem_body):
    """What only time or a person could give (lane H note 12)."""
    store.instruments.upsert({"id": "gc1", "lem_machine_uid": UID}, db=db)
    cs_store.cs_instrument.set_settings("gc1", {
        "bridge_enabled": True, "cs_inst_name": "GC2", "default_method": "DIESEL.M",
        "cal_name": "D2887 CAL"}, db=db)
    for item in (7, 9):
        cs_store.checklist.set("gc1", item, done=True, by="test", at=store.now_iso(), db=db)
    t0 = datetime.now() - timedelta(days=2)
    cs_store.timeline.add_many("gc1", [
        {"seq": -5, "at": t0.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "pre-run",
         "from": "STANDBY", "to": "PRERUN"},
        {"seq": -4, "at": (t0 + timedelta(seconds=40)).strftime("%Y-%m-%dT%H:%M:%S"), "kind": "state",
         "from": "PRERUN", "to": "RUN"},
        {"seq": -3, "at": (t0 + timedelta(minutes=12)).strftime("%Y-%m-%dT%H:%M:%S"), "kind": "state",
         "from": "RUN", "to": "POSTRUN"},
        {"seq": -2, "at": (t0 + timedelta(minutes=12)).strftime("%Y-%m-%dT%H:%M:%S"), "kind": "post-run",
         "from": "RUN", "to": "POSTRUN"},
        {"seq": -1, "at": (t0 + timedelta(minutes=13)).strftime("%Y-%m-%dT%H:%M:%S"), "kind": "state",
         "from": "POSTRUN", "to": "STANDBY"}], received_at=store.now_iso(), db=db)
    machine = next(m for m in lem_body["machines"] if m["machine_uid"] == UID)
    ends = {"IBP": "2887 IBP", "10% Recovery": "2887 T10", "50% Recovery": "2887 T50",
            "90% Recovery": "2887 T90", "FBP": "2887 FBP"}
    matched = {}
    for t in machine["qc_targets"]:
        end = t["test"].rsplit(",", 1)[-1].strip()
        matched[t["test"]] = {"at": store.now_iso(), "form": "corrected", "column": ends[end]}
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
            cdf_fixtures.blank_cdf(path, injected=injected, name="Blank")
        else:
            cdf_fixtures.sample_cdf(path, name=r["sample"], injected=injected)
        written.add(r["data_file"])


@pytest.fixture()
def lem():
    s = Stub()
    yield s
    s.close()


def test_a_failed_qc_holds_the_samples_pauses_and_alerts(tmp_path, lem, monkeypatch):
    lem.body = _lem_body()
    hub = prepared(tmp_path)                                  # tmp/data: gc1 calibrated, tokens
    _seed(hub.db, lem.body)
    monkeypatch.setattr(ops, "VIAL_VARIABLE", "TESTVIAL")     # lane A's phase-0 stand-ins
    monkeypatch.setattr(ops, "ABORT_COMMAND", "TESTABORT")

    with booted(tmp_path, extra_env={"LEM_URL": lem.url}) as (port, _proc, data_dir, _home):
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
```

- [ ] **Step 3: Run it**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_e2e_sequence.py -q`
Expected: PASS within about 2 minutes. If it fails, the failure is a seam between lanes. Don't change the test's assertions: find which lane's contract broke, fix it there with a unit test first, and run this again.

- [ ] **Step 4: Prove it can fail**

Temporarily set every AF26 limit in `_lem_body` to `-1000.0, 1000.0` (a sure pass) and run it again.
Expected: FAIL at `assert wait_for(held, ...)`: with a passing QC the sequence never pauses and 26-1183 is injected. Put the limits back.

- [ ] **Step 5: Commit**

```bash
git add tests/chemstation/test_e2e_sequence.py
git commit -m "v9 R: end to end: a failed QC holds the samples through a real agent and the fake ChemStation

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task R2: DEPLOY.md: ChemStation bridge and sequences (v9.0)

**Files:**
- Modify: `DEPLOY.md` (insert before `## After setup`)

- [ ] **Step 1: Write the section**

Insert this text before the line `## After setup`:

````markdown
## ChemStation bridge and sequences (v9.0)

v9.0.0 lets the hub read each GC's ChemStation and, once a GC's run setup
checklist is done, run sequences on it one vial at a time. Nothing controls a
GC after the upgrade: control is off on every GC until its checklist (Run
setup page) is finished, and the PC's own **Allow remote control** is off.

**On the upgrade:** the database is migrated to schema v5 (new tables and
columns, nothing changed) after a copy to `data\backups\pre-migrate-4-<time>.db`.
The agents update themselves within the hour. Rolling back to v8.3.0
(`updater.py rollback --app gc`) is safe for the database. A GC mid-sequence
stops after its current run, because the old hub never says "go". After a rollback, v8.3.0's **Purge** refuses the v5 database (it finds tables it doesn't know that refer to samples); upgrade again before purging.

### Phase 0 on a GC PC (once per GC, with ChemStation idle)

1. On the GC PC, open a command prompt in the agent folder
   (`%LOCALAPPDATA%\ASAPLabs\gc-agent\current`) and run
   `python -m gc_agent.chemstation.probe`. It only reads; it never sends a
   command to the instrument.
2. Read the report. It lists the DDE service name from `win.ini`, whether
   ChemStation answered, the status variables it read, and the instrument
   name. Send the report to whoever maintains the hub. It answers the
   spec's open questions 1, 4, 7 and 8. Open questions 2 (the vial
   variable) and 3 (the abort command) are answered with someone at the PC
   during a supervised try, then shipped as a v9.0.x patch. Until then,
   **Run vial** and **Abort** refuse with "not confirmed on this ChemStation
   yet".

### The hook macro (optional, read-only)

`agent\gc_agent\chemstation\hooks\asap_hooks.mac` adds one log line per run
start, run end, method load and ChemStation close to
`%LOCALAPPDATA%\ASAPLabs\gc-agent\cs_events.log`. The agent reads it if it is
there and works without it. To install: copy the file into ChemStation's
`Core` folder and add `macro "asap_hooks.mac", go` to the user macro
(`user.mac`), then restart ChemStation. Remove that line to uninstall.

### Run setup, per GC (Instruments > GC > Run setup)

1. **Bridge on** (admin): sends the bridge settings to the GC's agent.
2. **ChemStation found** and 3. **Status reads right**: automatic.
4. **Tray and vials** (admin): tray size, Blank / QC / CAL vials, the CAL
   name ChemStation will use, the default method.
5. **QC check matches LEM**: automatic once LEM names the QC sample and one
   AF26 has been read by both LEM and the hub.
6. **Alerts** (admin, Settings > Alerts): pick the ntfy topic, subscribe on
   each phone (the ntfy app, or the QR code), and send a test.
7. **A week of runs watched** (admin tick): compare the hub's timeline with
   ChemStation's logbook.
8. **Allowed at the PC**: at the GC PC, tray icon > **Allow remote control**.
   Turning it off there stops control at once.
9. **Each control tried once** (admin tick): with someone at the PC and a
   blank vial, open the 60-minute trial and try load method, run vial,
   pause before next, and abort.
10. **Remote control on** (admin).

Any of items 1, 2, 3, 5 or 8 failing later takes control away at once; the
run page says which.

### Alerts (ntfy)

Settings > Alerts holds the ntfy server (default `https://ntfy.sh`), the topic
(generated; treat it like a password, anyone with it can read the alerts),
and an optional access token. Alert text never contains customer names or
Lab IDs. The diagnostics bundle redacts the topic and token.

### LabVision picker

The sequence builder's **From LabVision** reads
`https://labvision.asaplabs.net/api/samples` (read-only). To point it
elsewhere, set `labvision_url` with the admin password, like `lem_url`.
````

- [ ] **Step 2: Check the anchors**

Run: `grep -n "## ChemStation bridge and sequences (v9.0)\|## After setup" DEPLOY.md`
Expected: the new heading, then `## After setup`, in that order.

- [ ] **Step 3: Commit**

```bash
git add DEPLOY.md
git commit -m "v9 R: DEPLOY.md: phase 0 probe, hook macro, run setup, alerts, LabVision

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task R3: Release notes v9.0.0

**Files:**
- Create: `docs/release-notes/v9.0.0.md`

- [ ] **Step 1: Write them** (house style: plain words, short, no internal names)

```markdown
**v9.0.0: Run sequences from the hub, a QC check that stops the GC, phone alerts, and a live rack.**

## Upgrading from v8.3.0

- Install as usual with Admin · Server > "Restart & install v9.0.0". The database gains new tables (nothing existing changes); a copy is kept first. Rolling back is safe.
- The GC PCs update themselves within the hour.
- **Nothing controls a GC after the upgrade.** Each GC has a Run setup page; control stays off until its checklist is done, and the PC must allow it too.
- Results, reports and what is uploaded to QBench don't change.

## New

- **Each GC's live state.** The run page shows what ChemStation is doing now: standby, running, which method, which sample, and for how long.
- **Sequences built in the hub.** Scan or paste Lab IDs, upload a CSV, or pick a day's samples from LabVision. Drag to reorder, insert or remove rows. Vials follow the order unless you type one. A Blank and the QC sample go first.
- **One vial at a time.** The hub tells the GC to start each vial only when it is safe to.
- **The QC check.** Every QC run is checked against LEM's limits as soon as its result is in. If it fails, the next vial does not start, the GC goes to **QC only**, and your phone gets an alert. Samples run since the last good QC are marked for checking.
- **QC only.** While a GC is QC only, only blanks, calibrations, QCs and tests can run. Run a calibration, assign its peaks, repeat until you are happy, then run a batch of QCs. A person ends QC only once the newest batch all passed.
- **Problems pause the sequence.** A stuck run, a ChemStation error, a vial that did not inject, or someone starting a run at the PC pauses the sequence and sends an alert.
- **Phone alerts** through ntfy (Settings > Alerts). No customer names or Lab IDs in them.
- **The rack.** A 100-vial tray shows which vials are loaded, running, done, or ran before a failed QC, over a timeline with the finish time.
- **A finish time that keeps up.** The estimate learns each GC's real run time.
- **Run setup.** A ten-step checklist per GC, from "bridge on" to "remote control on".

## Not yet

- **Run vial** and **Abort** wait for one check at each GC PC (the vial setting and the abort command). They come in a v9.0.x update. Until then the hub reads each GC and checks every QC, but does not start vials.
```

- [ ] **Step 2: Commit**

```bash
git add docs/release-notes/v9.0.0.md
git commit -m "v9 R: release notes v9.0.0

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task R4: CLAUDE.md, RELEASING.md, tests/README.md

**Files:**
- Modify: `CLAUDE.md` (Architecture section, Tests section), `RELEASING.md` (§2 table), `tests/README.md`

- [ ] **Step 1: CLAUDE.md Architecture**

Append to the end of the `## Architecture` section (before `## QBench gotcha`):

```markdown
**v9 ChemStation bridge (spec `docs/superpowers/specs/2026-12-01-chemstation-bridge-sequences-qc-design.md`, plan `docs/superpowers/plans/2026-12-01-v9-chemstation-bridge.md`).** The hub decides, the agent acts. Pure logic: `cs_rules` (names, mirrored by `agent/gc_agent/chemstation/rules.py`, pinned by `tests/fixtures/chemstation/name_rules.json`), `cs_settings`, `sequence_rules` (vials, mirrored by `static/js/sequence_logic.js`, pinned by `assign_vials_cases.json`), `gate` (the only place a vial gets a go), `qc_gate` (LEM limits, never LEM's colour), `eta`, `alerts_text` (no Lab IDs), `run_setup_rules`. Data: `cs_store` (schema v5 tables). Services: `cs_status`, `cs_control`, `sequences`, `qc_check`, `alerts` (ntfy outbox + Sender thread), `labvision`, `run_setup`, `cs_ticker` (15 s tick). Routes: `chemstation_api` (agent, `/api/agent/chemstation/` open by prefix, token-checked) and `sequences_api` (pages, reads, admin). Agent: `agent/gc_agent/chemstation/` (bridge thread owns DDE; `ops.py` is the only builder of command strings; `VIAL_VARIABLE`/`ABORT_COMMAND` stay `None` until phase 0 confirms them). A failed QC's verdict, QC only, the pause and the review notes commit in one transaction; alerts are queued after the commit.
```

- [ ] **Step 2: CLAUDE.md Tests**

Append to the `## Tests` paragraph: ``ChemStation is always `tests/fakes/fake_chemstation.py` (an in-memory state machine behind the agent's `Transport`); LEM limits come from the `tests/test_lem_machines.Stub` with `tests/fixtures/chemstation/lem_machines_2026-12-01.json`; ntfy and LabVision are local stubs. `tests/chemstation/test_e2e_sequence.py` runs a booted hub, a real agent and the fake ChemStation together.``

- [ ] **Step 3: RELEASING.md §2**

In the table row for **MAJOR**, append to its Examples cell: `; v9.0.0: the hub can start runs on a GC`.

- [ ] **Step 4: tests/README.md**

Add a line under its folder list: `- tests/chemstation/ — v9: pure logic (gate, QC judge, vials, ETA, alert text, checklist), cs_store, hub services and routes, the end-to-end test. tests/fakes/ — the fake ChemStation.`

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md RELEASING.md tests/README.md
git commit -m "v9 R: CLAUDE.md, RELEASING.md and tests/README.md for v9

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task R5: Whole-suite gate and the package

- [ ] **Step 1: Python suite** (in this worktree, nothing else running in it)

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests -q 2>&1 | tail -15; echo "exit=${PIPESTATUS[0]}"`
Expected: `exit=0`. Any failure: stop, find the lane, fix with a test first.

- [ ] **Step 2: Node suite**

Run: `node tests/js/run.js; echo "exit=$?"`
Expected: every line `PASS`, `exit=0`.

- [ ] **Step 3: Package dry run**

Run: `bash scripts/package_release.sh v9.0.0-local "$TMPDIR/gcpkg9" && unzip -l "$TMPDIR/gcpkg9/gc-hub-v9.0.0-local.zip" | grep -c "chemstation"`
Expected: the script succeeds, and the count is at least 20 (hub modules, agent subpackage, templates, JS, the hook macro).

- [ ] **Step 4: The agent package carries the bridge**

Run: `python -m pytest -p no:cacheprovider tests/test_release_package.py tests/agent -q -k "package" ; echo "exit=$?"`
Expected: `exit=0`.

### Task R6: Integration critic, then merge and tag (Ryan says when)

- [ ] **Step 1: Run the integration critic**

Dispatch a fresh reviewer with: the merged branch, `docs/superpowers/plans/2026-12-01-v9-chemstation-bridge.md` §8, and the spec. Not the lane summaries. It answers each of the ten questions with a test name or a code line. Anything it can't answer with evidence is a finding.

- [ ] **Step 2: Fix the findings**

For each finding: a failing test first, the fix, the test passing, a commit `v9 R: <finding>`. Re-run Task R5 Steps 1–2.

- [ ] **Step 3: Ask Ryan**

Show Ryan the critic's answers, the suite results, and the release notes. Ask: "Merge to main and push the v9.0.0 tag now? ASAPSV1 will stage it and wait for Restart." Do not push without a yes.

- [ ] **Step 4: Merge and tag (after Ryan's yes)**

```bash
git checkout main && git pull --ff-only origin main
git merge --ff-only feat/chemstation-bridge
set -o pipefail; python -m pytest -p no:cacheprovider tests -q; test $? -eq 0 && node tests/js/run.js && \
  git push origin main && \
  git tag -a v9.0.0 -m "v9.0.0: sequences from the hub, the QC check and QC only, phone alerts, the rack" && \
  git push origin v9.0.0
```

(`--ff-only` fails if main moved since the branch was cut. Then rebase the branch on main, re-run R5, and come back to this step.)

- [ ] **Step 5: Confirm the release**

Run: `gh run list --workflow=release.yml --limit 1; gh release view v9.0.0`
Expected: `completed success`, and two assets (`.zip`, `.zip.sha256`).

- [ ] **Step 6: Memory**

Update `~/.claude/projects/-Users-rynatical/memory/gc-hub-chemstation-bridge.md`: v9.0.0 tagged (date), what is live, and what phase 0 still has to answer.

## Lane R done when

- `python -m pytest -p no:cacheprovider tests -q` exits 0 and `node tests/js/run.js` exits 0 on the merged branch.
- `tests/chemstation/test_e2e_sequence.py` passes, and so does lane A's `tests/agent/test_cs_compat.py`.
- The integration critic's ten answers each cite evidence, and its findings are fixed.
- Ryan has said yes, and `gh release view v9.0.0` shows both assets.

## Critic brief

Try to make the end-to-end test pass while the product is wrong. Does it really prove nothing was injected after the failed QC (it reads the fake's own record, not the hub's)? Could the alert check pass because no alert was sent at all? Does the rollback test cover a 401 as well as a 404? Would DEPLOY.md's steps leave a GC controllable before item 9 was really tried? Do the release notes promise anything v9.0.0 does not do (Run vial and Abort wait for phase 0)?
