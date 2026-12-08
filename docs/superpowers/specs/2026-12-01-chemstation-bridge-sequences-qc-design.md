# ChemStation bridge, hub-built sequences, QC gate and QC only

**Status:** design approved by Ryan, 2026-12-01; rev 2 after a blind spec review (same day); rev 3 adds running on while the hub is unreachable (D17, same day). Not built.
**Builds on:** the Claude Doc "GC Hub ChemStation Bridge Spec"
(https://claude.ai/artifact/UUdmrEoe63rQeiHnAJytXr, rev 16): the DDE bridge in
the agent, its allowlist, the three switches and the request lifecycle. This
file repeats what an implementer needs from it, and replaces it where the two
differ (marked **changed**).
**Branch:** `feat/chemstation-bridge`, from v8.3.0 (main fast-forwarded to
v8.3.0 on 2026-12-01).
**Release:** one MAJOR release (v9.0.0). Control ships switched off and stays
locked per GC until that GC's run setup checklist is complete (§14).

## Contents

1. Decisions
2. What it does
3. Architecture
4. The ChemStation layer (agent)
5. The vial runner (agent)
6. Data model (hub, schema v5)
7. Sequences (hub)
8. Run ↔ result link
9. QC verdict
10. The gate
11. QC only
12. Alerts
13. ETA and the rack
14. Run setup page
15. Endpoints
16. Pages
17. Safety and permissions
18. When things go wrong
19. Testing
20. Rollout
21. Open questions (phase 0)
22. Later

## 1. Decisions

Ryan's, 2026-12-01, in the brainstorming session (mockups in
`.superpowers/brainstorm/*/content/`, not committed):

| # | Decision |
|---|---|
| D1 | All of it in **one release**, not one release per phase. Control is locked per GC until its setup checklist passes. |
| D2 | **The hub judges QC**, comparing its own fresh result with **LEM's limits** (`effective_specs` from LEM's public `/api/machines`). LEM's RED/GREEN colour is never the trigger (on 2026-12-01 LEM showed both GCs RED for "90% Recovery" while every latest AF26 cut was in spec). |
| D3 | The QC sample is whatever LEM names in `qc_targets` (AF26 today), never hard-coded. |
| D4 | **Hard stops:** a failed QC, and run problems (stuck > 10 min, ChemStation ERROR, a vial that did not inject). A dirty blank or a shifted CAL is not a stop. |
| D5 | **The agent starts one vial at a time, only when the hub says go.** Anything broken means the next vial does not start. Not a ChemStation sequence (rejected: it keeps injecting after a failed QC when the agent or hub is down, and needs unproven table writes and a pause command). |
| D6 | After a QC run the next vial waits for the verdict. The verdict normally lands during the oven cooldown, so the hold costs nothing. |
| D7 | **Alerts:** ntfy push to phones, plus the hub's notification panel. No email, no Teams. No customer names or Lab IDs in ntfy text. |
| D8 | **Sequences are built in the hub:** scan / type / paste Lab IDs, upload a CSV, or pick a day's D2887 samples from LabVision. Run order and the input are one panel; rows can be inserted, removed and dragged. The vial follows the run order; typing a vial pins it. |
| D9 | The hub adds a **Blank** and the **QC sample** at the start of every sequence. |
| D10 | **QC only** (renamed from "Recovery", which clashes with the "90% Recovery" cut names): after a failed QC, only Blank, CAL, QC and Test runs may start; customer samples wait. A failed QC turns it on; a person can too. **Only a person ends it**, and only after every QC in the latest batch passed. |
| D11 | Inside QC only, a **calibrate loop**: run CAL, assign its peaks on the existing Calibration page, repeat until happy, then run a batch of N QCs. |
| D12 | **Rack page = layout C:** a 100-vial tray over a timeline, the run list beside. |
| D13 | Starting, pausing, cancelling and every QC-only action need the **admin unlock** (the bridge spec's rule). |
| D14 | Each GC has its own PC and agent; a sequence runs on that GC's agent only. Every agent connects out to gc.asaplabs.net (Cloudflare tunnel to ASAPSV1); nothing listens on a GC PC. |
| D15 | A **run setup page** per GC (§14). |
| D16 | Later, not now: an optional camera on the GC PC sending pictures to the hub (§22). |
| D17 | **When the hub can't be reached, the GC runs on up to and including the next QC, then waits** for the hub to judge that QC. Every `go` carries a **lease**: the approved runs after it, up to and including the next `qc` run. Results and reports are kept on the PC and sent when the hub is back. No customer sample ever starts after a QC nobody has judged. Alerts stay hub-only (D7): the PC sends none. |
| D19 | **LEM down: results wait for a person** (Ryan, 2026-12-03, LEM's GC modules stopped since Nov 30): the hub keeps ingesting and processing every CDF as normal; while LEM isn't reading a GC, that GC's new results are marked **Needs vetting** and don't go out (results file, QBench upload) until a person approves them **in batches** on the hub (each batch = the samples covered by one QC run, shown with that QC's result). On automatically when LEM stops reading the GC or can't be reached; an admin can also switch it on or off. §23. |
| D18 | **Roll back from the browser** (Ryan, 2026-12-02): Admin · Server gets **Roll back to <previous version>** (admin password, the version typed to confirm). The hub asks the updater on ASAPSV1 through a `rollback-requested` file (like Restart & install's `switch-requested`); the updater switches to the release that last actually ran before the running one (its own switch history; the newest installed older release only when it has no history), holds the abandoned one so it is never reinstalled by itself, and the GC PCs' agents follow (they install whatever agent the hub serves). No remote desktop needed. |

**Rev 2 changes** (after the blind review): the queue lives only in the hub and the agent asks for each vial by name (no queue copy on the PC, no `start-queue`/`queue-update` ops); the gate holds while any earlier run is unsettled; a QC check needs every LEM test present; verdict and QC only commit together; every hold has a way out (§10); vials and file names freeze at start; the run setup checklist gains a supervised trial (it was circular); method snapshots are deferred (§22).

**Rev 3 change** (Ryan, after rev 2): D17. The agent may run the runs of its last lease while the hub is unreachable (§5 "When the hub can't be reached"); every other rule of rev 2 stands, and an answer from the hub (any answer) still ends the lease.

## 2. What it does

- Shows each GC's live run state (ChemStation's ACQSTATUS$, method, data file, sample, time in this state) on its run page.
- Builds a sequence in the hub and runs it on that GC, one vial at a time, with a 100-vial tray, a timeline and a live finish time.
- Judges every QC run against LEM's limits as soon as its result is processed; a fail holds the next vial, turns on QC only and alerts phones.
- Pauses the sequence and alerts on run problems.
- In QC only, runs CAL and QC batches and lets a person end it.

**Non-goals:** no raw ChemStation command text ever crosses from the hub; no method editing; no writing ChemStation sequence tables; no control while any switch is off; no method snapshots in v9.0.0 (§22).

## 3. Architecture

```
 Browser ──https──▶ Cloudflare ──▶ ASAPSV1: GC hub (Flask, SQLite, port 5560)
                                     │  reads LEM /api/machines (limits)
                                     │  reads LabCore /api/samples (LabVision picker)
                                     │  posts to ntfy (alerts)
                     ▲               │
       agent → hub only (https, bearer token, gc.asaplabs.net)
                     │
 GC-1 PC: agent ── DDE ──▶ ChemStation (GC 1)      GC-2 PC: agent ── DDE ──▶ ChemStation (GC 2)
```

- **The hub decides; the agent acts.** The hub holds sequences, runs, verdicts, QC only, ETA and alerts. The agent holds no queue: it asks the hub for the next vial and starts exactly the run the hub names. It is the only thing that sends DDE to ChemStation, and only from its allowlist.
- **Per GC.** An instrument has one agent (one token). Sequences, requests, the gate and QC only are per instrument; the hub never gives one GC's run to another GC's agent (the token decides the instrument).
- **No new inbound port.** Everything the hub tells an agent is an answer to a request the agent made: the heartbeat, the control long-poll (`wait=25`, under Cloudflare's 100 s limit) and the gate (`/next`).

## 4. The ChemStation layer (agent)

New package `agent/gc_agent/chemstation/`, shipped in the hub-built agent package. Stdlib only. Everything Windows-only is imported lazily so the package imports (and its tests run) on macOS/Linux.

| Module | Does |
|---|---|
| `dde.py` | Thin DDEML client over `ctypes` (DdeInitializeW, DdeConnect, DdeClientTransaction, DdeDisconnect, DdeUninitialize). CF_TEXT, decoded cp1252. Behind a `Transport` interface (`request(topic, item)`, `execute(topic, command, wait)`) so everything above it runs against an in-memory double. |
| `probe.py` | Reads the service name from `win.ini` `[PCS,<n>]` `_DDEOnline` (never hard-coded) for the bridge. `python -m gc_agent.chemstation.probe` prints a report and exits. **v9.0.1: files only** (win.ini and ChemStation.ini); its DDE requests crashed ChemStation on GC-2 (§21, "Phase 0 findings"). |
| `poller.py` | Reads the status set every 5 s (2 s while a run it started is in flight): `ACQSTATUS$`, `_MethodOn`, `_SequenceOn`, `_MethPath$`, `_MethFile$`, `_DataPath$`, `_DataFile$`, `_SAMPLE$`, `_InstName$`, plus SYSTEM Status (BUSY/READY). Keeps the last snapshot, the time it entered the current ACQSTATUS$, and every transition (an event). |
| `ops.py` | The allowlist (below). Each op: argument validator, preconditions on a fresh read, the exact command string(s), a post-check. No other code builds a command string. |
| `runner.py` | The vial runner (§5). |
| `executor.py` | Takes control requests (§15), checks local consent, runs them, reports. |
| `outbox.py` | Durable reports: every run report and event goes into `ledger.db` first and is sent in order; nothing is dropped on a network error. |
| `hooks/asap_hooks.mac` | Optional ChemStation macro: registers PreRun/PostRun/LoadMethod/CloseApp hooks that append one line each to `%LOCALAPPDATA%\ASAPLabs\gc-agent\cs_events.log`. Installed by a person (DEPLOY.md: copy the file, add one line to ChemStation's user macro); the bridge works without it. |

**Threads** (the agent today is one `tick()` loop; **changed**):
- the existing loop (scan, send, heartbeat, results mirror, self-update) is unchanged;
- one **bridge thread** owns the DDE instance (DDEML instances are tied to their thread) and runs the poller, the runner and the executor's ops; an `abort` request jumps ahead of everything else in its loop;
- one **control thread** does the long-poll (HTTP only) and hands requests to the bridge thread through a queue.

**Allowlist** (`ops.py`; status from the bridge spec, confirmed in phase 0):

| Op | ChemStation command(s) | Status |
|---|---|---|
| `load-method` | `LoadMethod _MethPath$, "<M>.M"` (CPWAIT, 60 s) | documented |
| `run-vial` | `_SAMPLE$ = "<name>"`, set the vial (variable confirmed in phase 0), `RunMethod _DataPath$,, "<file>"` (CPNOWAIT) | documented (vial variable to confirm) |
| `abort` | the Run Control abort command | to verify in phase 0 |

Pausing needs no command: the runner simply gets `hold`. `load-sequence`, `run-sequence` and `run-macro` from the bridge spec are **dropped** (D5).

**Argument rules** (agent and hub both enforce): method names `^[A-Za-z0-9_-]{1,32}\.M$` and present in the PC's latest inventory; sample names letters, digits, space, `_ - .`, 1–40 characters, no quotes; data file names `^[A-Za-z0-9_-]{1,32}$`; vial an integer from 1 to the GC's tray size.

**Interlocks** (agent, fresh read, before every execute):
- *Wait, don't refuse,* while the GC is idle but not ready (ACQSTATUS$ NOTREADY or PRERUN with `_MethodOn` 0, e.g. the oven cooling): the runner keeps the `go` and starts the vial when ACQSTATUS$ is STANDBY. (Idle and not ready for longer than `stuck_minutes` is a run problem, §5.)
- *Refuse* (a real fault): SYSTEM Status BUSY for over 60 s; `_SequenceOn` 1 or `_MethodOn` 1 (something else is running); `_InstName$` differs from the instrument name the hub sent; local consent off (`agent.json` `chemstation.control_enabled`, the tray's **Allow remote control**).

**Config** (`agent.json`, all off by default): `"chemstation": {"enabled": false, "instrument": 1, "dde_service": null, "control_enabled": false, "poll_seconds": 5}`. **Changed:** `enabled`, `instrument` and `dde_service` may also come from the hub's run setup page as `cs_config` in the heartbeat answer. The agent accepts only those three keys (`instrument` an integer 1–8; `dde_service` null or `^[A-Za-z0-9 _.-]{1,64}$`), writes them to `agent.json` and never touches `control_enabled`: only the person at the PC turns that on (tray).

**Self-update** waits while the runner has a run starting or in flight, so a release never cuts a run in half; between vials it may update (the next `/next` after the restart is handled as a restart, §5).

**Fallback:** if phase 0 shows DDE is not served, the hook macro plus the data folder still give read-only status. Control is then unavailable on that GC (the setup page says so); nothing polls inside ChemStation.

## 5. The vial runner (agent)

The runner keeps no queue. It knows only the run it is starting or watching (kept in `ledger.db`, so a restart knows it).

**When it asks.** Whenever the heartbeat answer names an active sequence for this GC (`cs_sequence: {id}`), or a `wake` control request arrives, and the runner has no run in flight, it asks `POST /api/agent/chemstation/sequences/<id>/next` with its last status block and `restarted` (true on the first ask after the agent started). It asks again every 5 s while the answer is `hold`.

**Only one answer starts a vial:** a well-formed HTTP 200 with `{"decision": "go", "run": {id, vial, name, kind, method, data_file, instrument_name}}` whose fields pass §4's rules. Anything else (`hold`, `stop`, a 4xx including an old hub's 401, a 5xx, a timeout of 10 s, a malformed body) means: start nothing, ask again later. `stop` also ends the asking until the heartbeat names a sequence again.

**On go:**
1. Interlocks (§4). Wait while not ready; on a fault, report the run `refused` with the reason and start nothing.
2. Load the method if `_MethFile$` differs (`load-method`).
3. `run-vial`. Post-check: ACQSTATUS$ leaves STANDBY within 60 s, else report `failed` ("did not start").
4. Report `started`, then `running` when ACQSTATUS$ reaches RUN, then `ended` when it is back in STANDBY with `_MethodOn` 0 (with the data file and the last status block). Each report goes through the outbox and is delivered before the runner asks `/next` again.

**Restart.** A restarted agent that had a run in flight reports it `unknown` (with what the status shows now) and asks with `restarted: true`; the hub pauses the sequence and alerts (§18). A restart also drops the lease (below).

**When the hub can't be reached** (D17). Every `go` carries a `lease`: the runs the hub has already approved to follow it, in order, up to and including the next `qc` run (§10 `gate.lease`). The agent keeps the newest lease in `ledger.db`. It uses the lease only when the hub is **unreachable**: for 2 minutes after the previous run ended, every try at `/next` (hub address and LAN address) failed with a network error, a timeout, a 5xx, or Cloudflare's block page. Then it starts the lease's next run exactly as if the hub had said `go` (same interlocks, same post-checks), marks the reports `offline: true`, and queues them in the outbox. After the lease's `qc` run it starts nothing more and keeps asking.
- **Any answer from the hub ends the lease.** A `go` replaces it with a new one; `hold`, `stop` and every 2xx/4xx answer (a 401 from a rolled-back hub included) void it. So a pause, a QC-only hold or a cancel takes effect at the next answer.
- **The lease also ends** after 12 hours, when the agent restarts, when local consent is turned off, and at the first run problem (`stuck`, `error`, `no-injection`, `external-run`) or refused/failed start.
- **When the hub is back**, the outbox delivers every report in order before the next `/next`; the hub records the runs as run while it was unreachable (`offline`), links their CDFs as usual (the scanner queues them meanwhile, as today), and judges the `qc` run when its CDF arrives.

**Events** the poller raises (sent through the outbox to `/events`):
- `external-run`: ACQSTATUS$ left STANDBY while the runner had no run starting or in flight (someone used the PC);
- `stuck`: a run the runner started sits in PRERUN, INJECTING or NOTREADY longer than `stuck_minutes` (default 10), or the GC is idle and not ready that long after the previous run ended, or SYSTEM is BUSY that long;
- `error`: ACQSTATUS$ ERROR or BREAK;
- `no-injection`: a started run went back to STANDBY without reaching RUN, or ended with no new data file (how ChemStation shows a missing vial is confirmed in phase 0).

Events raised while the hub is unreachable wait in the outbox like the run reports.

## 6. Data model (hub, schema v5)

One additive migration (schema v5). v8.3.0 still starts on a v5 database.

| Table / column | Holds |
|---|---|
| `agents.chemstation` (TEXT JSON), `agents.cs_seen` | Latest status block and when it came. |
| `instruments.cs_settings` (TEXT JSON) | Per GC: `bridge_enabled`, `cs_instrument` (1), `dde_service`, `tray_size` (100), `blank_vial` (1), `qc_vial` (2), `cal_vial` (100), `cal_name`, `default_method`, `stuck_minutes` (10), `verdict_minutes` (20), `qc_columns` (§9). Validated by `cs_settings.clean`. |
| `instruments.cs_control_enabled` | Hub-side control switch, default 0. |
| `instruments.cs_trial_until`, `cs_trial_by` | The supervised trial window (§14), NULL when none. |
| `instruments.qc_only_since`, `qc_only_by`, `qc_only_reason`, `qc_only_ended_at` | QC only (§11); `qc_only_since` NULL when off. |
| `cs_checklist` | `instrument_id, item, done_by, done_at, note`: the manual setup ticks (§14). |
| `cs_timeline` | `instrument_id, agent_seq, at, kind, from_state, to_state, method, data_file, detail`; 180 days, pruned by `hub.Maintenance`. |
| `cs_inventory` | `instrument_id, name, seen_at`: method names on the PC; replaced per upload. |
| `cs_requests` | Control requests: `id (csr_…), instrument_id, op, args, state, issued_by, issued_at, expires_at, delivered_at, accepted_at, finished_at, detail, error, status_after`. |
| `sequences` | `id, instrument_id, state, method, created_by, created_at, started_at, ended_at, paused_at, paused_by, pause_reason, qc_only_carrier, lease_expires_at`. States: `draft`, `starting`, `running`, `paused`, `finished`, `cancelled`. |
| `sequence_runs` | `id, sequence_id, position, vial, vial_pinned, name, kind (sample/test/qc/blank/cal), data_file, state, batch_id, added_in_qc_only, started_at, ended_at, sample_id, resolution, note, leased_at, offline`. States: `waiting`, `starting`, `running`, `ended`, `failed`, `refused`, `unknown`, `removed`, `skipped`. |
| `qc_verdicts` | `id, sample_id, revision, instrument_id, run_id, at, outcome (pass/fail/no-verdict), reason, cuts JSON, limits JSON (source, fetched_at), first` (1 for the verdict the gate uses). |
| `alert_outbox` | `id, at, instrument_id, event, title, body, priority, click, state, tries, next_try_at, sent_at, error`. |

- `store.EVENT_KINDS` gains (underscores, like the existing ones) `cs_control_changed`, `cs_request`, `cs_setup_ticked`, `cs_trial`, `sequence_started`, `sequence_paused`, `sequence_resumed`, `sequence_cancelled`, `sequence_finished`, `run_resolved`, `qc_failed`, `qc_only_started`, `qc_only_ended`; the Activity feed shows them.
- **Purge:** `qc_verdicts` joins `purge.OWNER_COLUMNS` (its rows go with their sample). `sequence_runs.sample_id` gets a new fate, **unlink**: set to NULL in the purge transaction, the run stays as a record. Both go into `KNOWN_REFERENCES`, pinned by `tests/test_purge.py`. The new instrument-keyed tables are not purged (they are instrument history, not sample data).
- ntfy topic and token live in `settings_kv` (`alerts_ntfy`); the diagnostics bundle redacts both (`diagnostics.is_secret_key` and the known-value pass).

## 7. Sequences (hub)

**Run kinds:** `sample` (customer), `test`, `qc`, `blank`, `cal`. The kind decides the gate in QC only (§10); a person picks it and it is audited.

**Names sent to ChemStation** (the CDF's sample name, so the hub's `cdf_lab_name` gives the Lab ID back): a sample's Lab ID; `Blank` for blanks (matches the pipeline's blank rule); the GC's `cal_name` for CAL; LEM's QC sample name for QC; a test's typed name.

**Building a draft.** The builder starts with Blank (pinned to `blank_vial`) and the QC sample (pinned to `qc_vial`) (D9). Rows come from:
- the scan box: Enter adds one; a paste with line breaks, commas, semicolons or tabs adds each;
- **CSV**: one Lab ID per line, or a header row with a Lab ID column (`Lab ID`, `LabID`, `Lab_ID`, `Sample ID`, `Sample`; case-insensitive) and optional `Vial` and `Kind` columns (the first line is a header when a cell is `Lab ID`, `LabID`, `Lab_ID` or `Sample ID`, or a cell is `Sample` and another cell is a column name; so `26-1183,sample` is data and `Customer,Lab ID,Vial,Kind` is a header); a row with a bad vial or kind is dropped with its reason; blank lines skipped; at most 200 rows; parsed in the browser (`sequence_logic.parseCsv`), checked again by the server;
- **LabVision by date**: `GET /api/labvision/samples?date=` (§15) lists that day's samples with a D2887 test; ones already on this rack or already run (a final run of that Lab ID in the hub) are shown greyed with why.

New rows go to the end, or below the row whose **+** was pressed (a dashed "new rows go here" line, until "back to the end"). Drafts are saved on the server as the person edits (debounced), so a refresh or another browser shows the same draft; one draft per GC.

**Vials in a draft** (`sequence_logic.assignVials`, mirrored in Python `sequence_rules.assign_vials`, pinned together by one shared case file): a row with a typed vial keeps it (`vial_pinned`). Every other row gets the lowest free vial in run order, skipping pinned vials and the GC's reserved `blank_vial`, `qc_vial` and `cal_vial`. Two rows on one vial is a **clash** unless both are the same reusable kind on that kind's saved vial (Blank on `blank_vial`, QC on `qc_vial`, CAL on `cal_vial`: re-injecting from one vial). A vial above `tray_size` is an error. Clearing a typed vial unpins it.

**Vials freeze at start.** Once a sequence leaves `draft`, every run's vial is fixed: reordering or removing runs never moves a vial (the tubes are already in the tray). A run inserted later gets the vial typed for it, else the lowest vial no run of the sequence has used and not reserved; reusable kinds take their saved vial.

**Data file names** come from the run id, never the position: `<INST>_R<run id, 6 digits>`, e.g. `GC2_R000417` (unique for ever; phase 0 confirms length and characters).

**Checks** (`POST /api/sequences/check`, session, no side effects; run again on start): every name follows §4's rules (refused with the reason); no clashes; method in the GC's inventory; ≤ 200 runs; notes (not errors) for a Lab ID that appears twice and for one already run in the hub ("ran on GC-1 yesterday · run again?").

**Lifecycle:**
- `draft` → **Start** (admin): the checks again, then refused with 409 and a reason if the gate would hold the first run for anything but `waiting-qc` (control off, agent offline, bridge not ok, GC busy, another sequence starting/running/paused on this GC, QC only with a sample first). Otherwise → `starting`, and the hub sends a `wake` request.
- `starting` → `running` when the agent's first `/next` for it arrives; back to `draft` with "the GC PC didn't answer" if none comes within 2 minutes (nothing runs late).
- `running` ↔ `paused` by a person (admin) or by the hub (§10). Pause takes effect before the next vial; the run in progress finishes.
- → `finished` when no run is `waiting`, `starting` or `running` and every run is settled (§10); → `cancelled` by a person (typed GC name). Both final.
- **Discard** deletes a draft.
- While running or paused, a person (admin) can insert runs, remove waiting runs and reorder waiting runs; these change the hub's list only (the agent asks for each vial anyway). **Abort** (stop the run in progress) is separate, needs the typed GC name, and uses the `abort` op.
- **One active sequence per GC** (`starting`, `running` or `paused`). A finished or cancelled sequence stays for the record; "Put back in the queue" copies runs into the active one, or into the draft.

## 8. Run ↔ result link

- The agent knows each run's data file. When the scanner queues a CDF whose stem equals a recent run's data file stem, or which lies inside `<data file>.D`, the upload carries `X-GC-Run: <run_id>`.
- `pipeline.submit` stores the run id with the sample; `sequence_runs.sample_id` is set in the same transaction (only for a run of the token's own instrument).
- No header (export landed elsewhere, or a manual run): the hub links a sample to a run of its instrument whose `name` equals the CDF's Lab ID and whose `started_at`–`ended_at` contains the injection time (± 2 min). No match: the sample is not linked (a manual run).
- Where ChemStation writes the ANDI export is a phase 0 finding (§21).

## 9. QC verdict

**Which samples.** A sample is judged when its first final revision commits (the Worker's `on_final`), and it is either linked to a run of kind `qc`, or not linked to any run and its Lab ID equals (case-insensitive) a QC sample name in LEM's `qc_targets` for the instrument's LEM machine (so a QC run started by hand at the PC is judged too).

**Limits.** From LEM's `effective_specs` for `instruments.lem_machine_uid`. `lem_machines.py` gains `qc_specs(url, uid)` with its own parser (the existing `normalise` keeps only uid/title/status/closed), same fetch rules (8 s deadline, `User-Agent: gc-hub/<version>`, 1 MB, no proxy). An entry is valid when `test_name` and `sample_id` are non-empty strings and `expected`, `low`, `high`, `correction` are finite numbers with `low ≤ high`. The last good answer per machine is kept in `settings_kv` with `fetched_at` (survives a restart). Limits older than **24 h** are not used.

**The tests a QC sample needs** are exactly LEM's `qc_targets` entries for that sample. Each must have one valid `effective_specs` entry; if any is missing or invalid, or the sample has no targets at all, the outcome is **no verdict** ("LEM's limits for AF26 are incomplete"), never a pass.

**Values come from the revision's own result row** (the stored `sample_results` revision, through the same column names as the results CSV), not from the export ledger: a sample that was never exported is still judged.

**Pairing tests with result columns.** `cs_settings.qc_columns` maps each LEM test name to one of the hub's 31 result columns. Default by the test name's ending: `IBP` → `2887 IBP`, `10% Recovery` → `2887 T10`, `50% Recovery` → `2887 T50`, `90% Recovery` → `2887 T90`, `FBP` → `2887 FBP` (LEM's own GC mapping uses the 2887 columns). **The pairing check** (`qc_gate.pairing_check`) takes LEM's `last_qc_value` and `last_qc_at` per test, finds the hub's line LEM last read on this GC (v9.2: `last_qc_at` is when LabStation's module read the line from the results CSV, ~15 min or, while vetting holds it, days after the injection, in the bench's local time; so the candidates are this GC's export-ledger lines of the QC sample written (`hub_appended_at`, UTC) from 24 h before `last_qc_at` to 60 s after it, newest first, each as written (its own revision), and the line is the first that holds LEM's last value for every test that has one (in its paired column or another result column), at least one; none: `unknown`), and compares the paired column both raw and with `correction` added (within 0.005). Per test: `matches` (and which form matched, recorded: this answers open question 5), `differs` (both values, and the column that does match if one does) or `unknown` (no such run in the hub yet). It needs at least one test and every target test.

**Judging** (`qc_gate.judge`, pure): for every target test, value = the paired column of the revision, plus `correction` if the pairing matched in the corrected form (until known, plus `correction`); pass when `low ≤ value ≤ high`. Any cut outside, or a paired cell empty, is a **fail**.

**Recorded** in `qc_verdicts` (outcome, cuts, the limits used and their source and age). The gate uses the verdict of the **first** final revision of a run. A later revision (reprocess) is judged and shown, but does not change the gate or QC only by itself.

**A fail** commits, **in one transaction**: the verdict, QC only on (§11), the sequence's hold, and the review note "ran before a failed QC (<time>)" on each sample that ran before it. Then (after the commit) the urgent alert (§12). **Samples that ran before it** = this GC's samples, other than blanks, CAL and QC samples, injected after the latest of: the GC's last passing QC verdict's injection, the end of the GC's last QC only, and 24 hours before the failed QC; and before the failed QC's injection.

**No verdict** (limits missing, too old or incomplete) is recorded as `no-verdict`, holds (§10) and alerts. It is re-judged when fresh limits arrive: the LEM fetch runs every 60 s while any run of an active sequence has a `no-verdict`, and on success re-judges it in place (the first verdict becomes pass or fail).

## 10. The gate

`gate.decide(facts) -> (decision, reason, run)`, pure, one place, called for every `/next`. "Settled" means a run is `ended` (with its verdict, if it is a `qc` run), `removed` or `skipped`, or has a `resolution` (below). In order, the first that applies wins:

| # | Condition | Answer |
|---|---|---|
| 1 | The sequence is `cancelled` or `finished` | `stop` |
| 2 | Hub control off for this GC (switch off, or checklist items 1–3, 5 or 8 failing), unless a trial window is open (§14) and the next waiting run is a `blank` on `blank_vial` | `hold` `control-off` (with the item) |
| 3 | The sequence is `paused` | `hold` `paused` |
| 4 | A run of this sequence is `starting` or `running` | `hold` `run-in-progress` |
| 5 | A run of this sequence is `failed`, `refused` or `unknown` with no `resolution` | `hold` `needs-a-person` (the hub has already paused it, so 3 normally answers first) |
| 6 | A `qc` run of this sequence has ended without a first verdict, or its first verdict is `no-verdict` | `hold` `waiting-qc` / `no-limits`; after `verdict_minutes` with no verdict, alert "QC result is late" |
| 7 | The next waiting run is a `sample` and QC only is on, or the GC's latest first verdict since QC only last ended is a fail, or the nearest `qc` run before it failed or was treated as failed (unjudged, re-run or skipped: `waiting-qc`) | `hold` `qc-only` |
| 8 | No waiting run | `hold` `nothing-to-run` (and the sequence becomes `finished` when every run is settled) |
| 9 | Otherwise | `go` with the first waiting run (by position), marked `starting` |

**A lost `go`.** If the answer carrying a `go` never reaches the agent, the run stays `starting` and row 4 would hold for ever. The agent asks `/next` only with nothing starting or in flight and every report delivered, so an ask (not `restarted`) whose status shows no run in flight, more than 15 s after the `go`, means the answer was lost: the hub answers `go` again for that same run, with the same attempt and data file, and a fresh lease.

A `failed`, `refused` or `unknown` report, a run problem event (`stuck`, `error`, `no-injection`), an `external-run` event or a `restarted` ask **pauses** the sequence (with the reason) and alerts.

**The lease** (`gate.lease(facts, go_run) -> run ids`, pure; D17): after a `go` for run R, the waiting runs that follow R in position order, each included only if the gate would let it through once the runs before it end normally, stopping after the first `qc` run. Empty when R is a `qc` run, while a trial window is open, or when the next run is a `sample` and QC only is on (or the latest first verdict is a fail). At most 50 runs. The hub gives each leased run its data file name at once (`leased_at` set), keeps it if a later lease includes the run again, and sets `sequences.lease_expires_at` (12 h).

While the agent is silent (no heartbeat for 90 s) and holds an unexpired lease, the run page says which runs the GC may still start on its own ("may run on its own up to vial 14, the AF26"). A leased run can't be removed or moved then (409: "the GC may already be running it; wait until it checks in"); a pause is accepted and takes effect at its next answer.

**Every hold has a way out** (admin, on the run page):
- **Resume** a paused sequence (after the cause is cleared).
- **Resolve a run** that is `failed`, `refused` or `unknown`: *retry* (the run goes back to `waiting` at the front, same vial, a new data file name), *skip* (`skipped`, the sequence goes on without it; never a `qc` run) or, for `unknown`, *it ran* (`ended`; its result links when the CDF arrives).
- **Resolve a QC run with no verdict:** *re-run QC* (a new `qc` run at the front; the old one is settled as "no result") or *treat as failed* (QC only starts as for a fail). A QC run is never passed by hand.
- **QC only** ends only as in §11.

## 11. QC only

- **Starts** on any failed QC verdict of the GC (automatic, `by` = "QC check", in the verdict's transaction), or by a person (admin, with a reason). Recorded on the instrument and as an `instrument_events` row.
- **While on**, the gate holds `sample` runs (§10 row 7). The run page shows the QC-only banner (the failed cuts against LEM's limits), the samples that ran before the failed QC, and the "Get <GC> back to green" card.
- **Where QC-only runs go:** at the front of the active sequence's waiting runs. With no active sequence, the first QC-only action creates one (`qc_only_carrier = 1`, no customer samples) and starts it the normal way (`starting` → `running`).
- **Calibrate** (optional, repeatable): **Run calibration** inserts a Blank (if "Blank first" is ticked) and a CAL run on `cal_vial` with `cal_name`, `added_in_qc_only = 1`. Each CAL run is listed with its time and peak state; **Open** goes to `/calibration?instrument=<id>&sample=<sample_id>` (the existing page, which gains this preselect), where the person assigns peaks and saves (the existing `pipeline.on_calibration_saved` path). The list shows which run's assignments are the GC's calibration now, who saved them and when.
- **QC batch:** **Run <QC> × N** (1–10) inserts N `qc` runs with one new `batch_id`. Each shows pass, fail or no verdict and its cuts, and which calibration and correction factors its result used.
- **Ends** only by a person (admin): **End QC only and resume** or **End QC only, stay paused**. Allowed only when the newest batch (the `batch_id` of the most recently started `qc` run since QC only began) has every run passed and none waiting, starting or running. Logged with the name; sets `qc_only_ended_at`.
- **Samples before the failed QC:** listed; **Put back in the queue** inserts copies of them after the runs added in QC only (or chosen ones).
- A person can also **add a blank or test run** at the front.

## 12. Alerts

**Channel:** ntfy (`alerts.py`). Settings → Alerts (admin): server URL (default `https://ntfy.sh`), topic (generated: 24 random URL-safe characters, shown with a subscribe link and QR code), optional access token, a toggle per event, **Send test**.

| Event | Priority | Text (example) |
|---|---|---|
| QC failed | urgent | "GC-2: QC failed, sequence held" / "AF26 90% read 329.1 (limits 331.5–338.3). Held before vial 13; nothing else injected. GC-2 is QC only." |
| Sequence paused (run problem, refused/failed/unknown run) | urgent | "GC-2: sequence paused" / "Stuck in NOTREADY for 12 min at vial 14." |
| QC result late / can't judge QC | urgent | "GC-2: no QC result after 20 min" / "GC-2: can't judge QC, LEM's limits are unavailable" |
| Agent or ChemStation offline while a sequence is active | urgent | "GC-2: the GC PC stopped answering" |
| Someone used the PC / agent restarted mid-sequence | high | "GC-2: sequence paused, a run was started at the PC" |
| Sequence started / finished | default | "GC-2: sequence finished, 40 runs" |
| QC only ended | default | "GC-2: QC only ended by Ryan" |

- No customer names or Lab IDs, ever: `alerts.compose` builds text only from the instrument name, numbers, cut names, vial numbers and fixed words (tested with inputs that carry a Lab ID and a customer).
- Click opens `<hub URL>/instruments/<id>/run`.
- Every alert also goes to the hub's notification panel (`NotificationStore.add`).
- **Delivery:** `alert_outbox`, sent by a hub thread (started in `hub.start`, beside `Maintenance`): stdlib HTTP POST, 8 s deadline, `User-Agent: gc-hub/<version>`, retries at 30 s, 2 min, 10 min, 30 min, then failed with one hub notification. Never blocks the Worker, a request or the gate.

## 13. ETA and the rack

**ETA** (`eta.estimate`, pure): the time left in the current run plus, for each waiting run, the cycle time for its method on this GC. Cycle time is the median start-to-start gap of the last 20 runs of this GC and method that started one after another in a sequence. With fewer than 5 such runs, the median gap between consecutive injection times of that GC's samples on the same day, at most 90 min (the hub's history); with none, 20 min. While held for `qc-only`, `paused` or `needs-a-person`, the run page shows "on hold" and the time it was due; held for `waiting-qc`, the estimate continues. Recomputed on every status event, sent over `/api/live`.

**Rack** (layout C): the tray is `tray_size` vials (default 100) in rows of 10. Vial states, derived from runs: empty; loaded and waiting; blank (dashed ring); QC (thick ring); CAL; injecting now (filled, pulsing); done; ran before a failed QC (amber); failed QC (red); waiting in QC only (dashed amber); two runs on one vial (red, builder only). Hovering a run row lights its vial. The timeline is one block per run in order, with "now", the next QC and the finish time.

## 14. Run setup page

`/instruments/<id>/run-setup` (session to view; admin to change). One checklist, in order; each item says what it needs and who does it. Derived from live facts where possible (like `setup_state.py`); ticked by a person only where no fact can prove it.

| # | Item | Done when | Who |
|---|---|---|---|
| 1 | **Bridge on** | `cs_settings.bridge_enabled` and the agent reports a `chemstation` block | admin here (sent to the agent as `cs_config`) |
| 2 | **ChemStation found** | the block's `bridge` is `ok`; shows the service name and whether ChemStation's instrument name matches | automatic |
| 3 | **Status reads right** (gate A) | ACQSTATUS$ and `_MethFile$` read, and the timeline holds at least one run start and end | automatic |
| 4 | **Tray and vials** | tray size, Blank / QC / CAL vials, CAL name and default method saved | admin |
| 5 | **QC check matches LEM** | the LEM machine is set, LEM names a QC sample with targets, and no target test `differs` with at least one `matches` per target test ever recorded | automatic (columns changed here by admin) |
| 6 | **Alerts** | ntfy topic set and a test sent | admin (global setting, shown here) |
| 7 | **A week of runs watched** (gate B) | a person ticks it after comparing the timeline with ChemStation's logbook; the page shows how many days and runs the timeline holds | admin tick, name logged |
| 8 | **Allowed at the PC** | the agent reports local consent on | the person at the PC (tray: Allow remote control) |
| 9 | **Each control tried once, with someone at the PC** (gate C) | a person ticks it after a **supervised trial**: an admin opens a 60-minute window (typed GC name, "someone is at the PC") in which the gate answers for a trial sequence of blank-vial runs only; the page lists `load-method`, `run-vial`, pause before next and `abort`, each with its last try | admin tick, name logged |
| 10 | **Remote control on** | `cs_control_enabled` | admin; the switch is disabled until 1–9 are done |

- The trial needs items 1–8; it allows only `blank` runs on `blank_vial`, ends by itself after 60 minutes or when someone ends it, and is logged (`cs_trial`).
- Items 7 and 9 stay ticked until someone unticks them. Items 1–3, 5 and 8 are re-derived every time: a GC whose ChemStation disappears, whose pairing **differs**, or whose PC consent is turned off loses control at once (the gate holds `control-off`, naming the item). An `unknown` pairing (e.g. LEM moved to a new QC standard) does not revoke control once every target test has matched before.
- The instrument page links here ("Run setup · 6 of 10"); the sidebar's setup item counts it for an instrument whose bridge is on.

## 15. Endpoints

**Agent ↔ hub** (extends contract §1: bearer token, JSON, `{"error"}`). Every path below starts with `/api/agent/chemstation/`, and that prefix becomes an **open** route class in `web_auth.route_class` (token-checked by the handler, never session-gated) and a non-activity prefix in `app._NON_ACTIVITY_PATHS`, so path ids do not need exact entries.

| Method and path | Purpose |
|---|---|
| `POST /api/agent/heartbeat` (extended) | Request adds optional `chemstation`: `{bridge: ok|disabled|no-chemstation|dde-error|cp-busy-stuck, service, cp_status, acq_status, acq_status_since, method_on, sequence_on, method, data_file, sample, inst_name, control_enabled, run: {id, state}|null, polled_at}`. Response adds `cs_config` (§4) and `cs_sequence: {id}|null` (the active sequence, `starting`/`running`/`paused`). |
| `POST …/events` | `{"events": [{seq, at, kind, from, to, method, data_file, detail}]}`, ≤ 500; kinds: `state`, `pre-run`, `post-run`, `method-loaded`, `cs-closed`, `stuck`, `error`, `no-injection`, `external-run`. Answer `{"acked_seq"}`. |
| `POST …/inventory` | `{"methods": [names]}`. |
| `GET …/control?wait=25` | Long-poll: `{"request": {id, op, args, issued_by, issued_at, expires_at}}` or 204 after 25 s. Ops: `wake`, `load-method`, `abort`. A request not accepted within 2 min expires; `abort` supersedes any undelivered request. |
| `POST …/control/<request_id>` | `{"state": accepted|done|refused|failed, detail, error, status_after}`; 409 = cancelled or expired, do not run. |
| `POST …/sequences/<id>/next` | `{restarted, status}` → `{decision: go|hold|stop, reason, run, lease}` (§5, §10); `lease` is a list of runs in the same shape as `run` (empty unless `go`). A sequence of another instrument is 404. |
| `POST …/runs/<run_id>` | `{state: started|running|ended|failed|refused|unknown, at, data_file, error, status_after, offline}`; repeated reports are idempotent. A report for a leased run is accepted even though the hub never said `go` for it (its `data_file` must match). |
| `POST /api/ingest` (extended) | Optional header `X-GC-Run: <run_id>`. |

**Hub, read (session):** `GET /api/instruments/<id>/chemstation` (status, age, live, time in state), `…/chemstation/timeline`, `…/chemstation/requests[/<id>]`, `GET /api/instruments/<id>/sequences?state=&limit=`, `GET /api/sequences/<id>` (runs, verdicts, gate answer, ETA), `GET /api/instruments/<id>/qc` (QC only, latest verdicts, pairing check, limits age), `GET /api/instruments/<id>/run-setup`, `GET /api/labvision/samples?date=YYYY-MM-DD`, `POST /api/sequences/check` (validation only, no side effects).

**Hub, change (admin password in the JSON body, cross-site guard, 64 KiB):**
- under `/api/admin/instruments/<id>/`: `chemstation/settings` (`cs_settings`, `control_enabled`), `run-setup/tick` (`{item, done}`), `run-setup/trial` (`{confirm, end?}`), `draft` (save: `{runs, method}`), `draft/discard`, `draft/start`, `chemstation/abort` (`{confirm}`), `qc-only/start` (`{reason}`), `qc-only/end` (`{resume}`), `qc-only/run-calibration` (`{blank_first}`), `qc-only/run-qc` (`{count}`), `qc-only/requeue` (`{sample_ids}`);
- under `/api/admin/sequences/<id>/`: `pause`, `resume`, `cancel` (`{confirm}`), `runs` (`{insert|remove|move}`), `runs/<run_id>/resolve` (`{action: retry|skip|ran|rerun-qc|treat-as-failed}`);
- `POST /api/admin/alerts/settings`, `POST /api/admin/alerts/test`.

Answers: the changed object (200), or 409 `{error, reason}` for a refusal, 400 for a bad argument. Nothing here waits on the GC: draft/start answers once the sequence is `starting`; the page follows it through `/api/live`.

**Route fates:** every new route goes in `tests/test_route_fates.py` with its auth class. These calls are not long work (no job), so not in `LONG_WORK`; the agent prefix is asserted open-by-prefix and token-checked by a test that calls each agent route without a token (401) and with another instrument's token (403/404).

**LabVision** (`labvision.py`, like `lem_machines.py`: server-side, read-only, 8 s deadline, 60 s cache): `GET <labvision_url>/api/samples?start=D&end=D&test=<each D2887 test name>`; `labvision_url` defaults to `https://labvision.asaplabs.net` (admin setting). Whether that endpoint needs a sign-in is open (§21); if it does, an admin-entered read-only key, stored like the QBench secret.

`/api/live` gains `chemstation` (per instrument: state, time in state, active sequence id, gate reason, ETA, QC only) and the `sequence`, `qc` event kinds.

## 16. Pages

All extend `_layout.html` (tokens, both themes, the version badge, a way home, the mobile rules) and build agent strings with `textContent` only.

- **Run page** `/instruments/<id>/run` (layout C): the top bar (GC, state pill, QC-only pill, the running run, ETA, Pause after this run / Resume / Cancel / Abort), the tray, the timeline, the run list (scrollable, with verdicts and the resolve actions on runs that need a person), and in QC only the banner and the "Get <GC> back to green" card (§11). A GC with no active sequence shows its live state and **New sequence** (or its saved draft).
- **Sequence builder** (a sheet over the run page): run order and the scan box in one panel; Upload CSV; From LabVision (a drawer with a date picker); vial cells (pin by typing); **+** to insert below, **×** to remove, drag to reorder; the tray beside; the duration and "done ~… if started now"; **Check & start**; Discard.
- **Run setup** `/instruments/<id>/run-setup` (§14).
- **Settings → Alerts** (§12).
- **Instruments page:** each GC card gains its run state and a link to its run page; the instrument detail page links Run and Run setup.
- **Calibration page:** accepts `&sample=<id>` to open that run.

Pure logic in node-tested modules: `sequence_logic.js` (vials, clashes, CSV, paste splitting, insert point, duration), `run_view.js` (vial states, timeline blocks, ETA text, gate reason wording), `run_setup_logic.js` (checklist wording).

## 17. Safety and permissions

- **Three switches** before anything moves: the hub's `cs_control_enabled` (only after the checklist, §14; or the trial window), the PC's **Allow remote control**, and the admin password on the call. Turning off any one stops control at once.
- **Fail closed:** the agent starts a vial only on a well-formed `go` (§5), or from the lease of its last `go` while the hub is unreachable (D17), which never reaches past the next QC; every other answer, error or silence starts nothing. The gate holds while any earlier run is unsettled (§10 rows 4–6).
- **Allowlist only.** The agent builds every command string from an op name and validated arguments; no code path from a hub payload to command text (a test walks `ops.py` and the runner to prove it).
- **A QC is never passed by hand**, and an incomplete or missing set of limits is never a pass (§9).
- **Typed confirm** (the GC's name) for abort, cancel and the trial.
- **Audit:** every request, refusal, outcome, sequence change, run resolution, QC verdict, QC-only start/end, checklist tick and trial is an `instrument_events` row with the signed-in name; the agent logs every command string it sent.
- **Read-only to LEM and LabCore.** The hub never writes to either.
- **Kinds are trusted to the person who sets them** (a customer sample marked `test` would run in QC only); the kind is shown on the run list and in the audit.

## 18. When things go wrong

| Situation | What happens |
|---|---|
| A QC fails | §9: held before the next vial, QC only, samples since the last good QC noted, urgent alert. |
| QC result does not arrive | Held; at `verdict_minutes`, urgent alert; a person re-runs QC or treats it as failed (§10). |
| LEM unreachable or incomplete | Limits ≤ 24 h old and complete are used; otherwise `no-verdict` → held, urgent alert, re-judged when limits return. |
| Stuck, ERROR, no injection | Paused, urgent alert; the run waits for a person (§10). |
| A vial start is refused (a real fault) | Paused, urgent alert; a person resolves the run. |
| Someone starts a run at the PC | Paused, alert. |
| The agent restarts mid-sequence | Paused, alert; a run that was in flight is `unknown` until a person resolves it. |
| A run report is lost on the network | The agent's outbox resends it before it asks again; meanwhile the gate holds (`run-in-progress`). |
| The agent or network goes silent (no heartbeat for 90 s) while a sequence is active | Urgent alert, naming how far the GC may run on its own (its lease). The agent runs its lease (D17) and then starts nothing. |
| The hub is down or unreachable | The GC runs its lease up to and including the next QC, keeps every result and report on the PC, then waits. No alert can go out (D7). When the hub is back the reports arrive in order, the QC is judged, and a default-priority alert says how many runs ran while it was unreachable. |
| The hub restarts | All state is in SQLite; the agent keeps asking `/next` (running its lease if the restart takes over 2 minutes) and gets answers again when it is back. |
| ChemStation closed | `bridge` = `no-chemstation`; the gate holds `control-off` ("ChemStation not found"); alert if a sequence was active. |
| A control request is not picked up | Expires after 2 min; the page says so; nothing runs late. |
| ntfy unreachable | Retries (§12); after the last, a hub notification. |
| Rolled back to v8.3.0 mid-sequence | The old hub answers 401 to `/next`: an answer, not silence, so it voids the lease, and the GC stops after the current run. |

## 19. Testing

TDD throughout: a failing test first, then the code. Each lane gets a blind critic review (a fresh agent with the code, not the conclusions) before it merges, and an integration critic reviews the seams.

- **Fake ChemStation:** `tests/fakes/fake_chemstation.py`, an in-memory state machine (ACQSTATUS$, `_MethodOn`, run timing, cooldown NOTREADY, ERROR, stuck, no-injection, a run started outside the agent) behind the `Transport` interface; a Windows CI leg runs a real DDEML server with the same behaviour against `dde.py`.
- **Ops:** every argument rule, interlock (wait vs refuse), exact command string and post-check, including timeouts; no command text from a hub payload.
- **Runner:** against the fake and a fake hub: only a well-formed `go` starts a vial (every other answer, status and body tried); with the hub unreachable the lease runs up to and including its QC and nothing after it; any hub answer (hold, 401, 404) voids the lease; a restart, consent off, a run problem or 12 hours end it; offline reports are delivered in order when the hub is back; not-ready waits; reports survive a dropped connection; restart mid-run; external run; every run problem; abort jumps the queue; self-update waits for a run in flight.
- **Hub pure logic:** `gate.decide` (every row of §10, in order, plus the lost-report case), `gate.lease` (stops after the first QC, empty after a QC go, in a trial, before a sample in QC only, capped at 50), `qc_gate.judge` (pass, each cut out, empty cell, correction, no limits, old limits, missing target test, an invalid entry dropped, today's stale-RED machine record), `pairing_check`, `assign_vials` (Python and JS on one shared case file, plus frozen vials after start), `eta.estimate`, `alerts.compose` (no Lab ID or customer), the QC-only state machine (start in the verdict's transaction, batches, end rules), "samples before the failed QC" bounds.
- **Protocol:** the new agent routes in the style of the ingest tests (auth by prefix, another instrument's token, size caps, unknown ids, expiry, cancel races, repeated reports, a disabled instrument).
- **Store:** migration v4 → v5, and v8.3.0's store starting on v5; purge of a sample with a verdict and a linked run.
- **Pages:** node tests for `sequence_logic`, `run_view`, `run_setup_logic`; Selenium smoke for the run page, builder, QC-only card and run setup in both themes at 1366×768, 1440×900 and 390 px (AA, no sideways scroll, nothing under the version badge).
- Run suites in their own worktree with `-p no:cacheprovider`; gate every push on pytest's own exit status.

## 20. Rollout

1. Tag v9.0.0 (MAJOR: new behaviour and pages; schema v5, additive). The agent package ships with it; agents update themselves.
2. On GC-2: run `python -m gc_agent.chemstation.probe` with ChemStation idle and read the report (phase 0). Record the answers to §21 in this spec. Done 2026-12-03: the probe's DDE requests crashed ChemStation, so v9.0.1 locks the bridge off and the probe only reads files (§21, "Phase 0 findings").
3. Run setup items 1–6 on GC-2; watch a week (item 7).
4. Turn on Allow remote control at the PC (item 8). With someone at the PC and a blank vial, run the trial (item 9) and tick it. Turn on remote control (item 10).
5. GC-1 joins once its PC runs the agent (the GC-PC cutover in DEPLOY.md) and the same checklist passes.

Rolling back to v8.4.0 is safe for the store (additive) and for a running GC (§18, last row). From v9.0.0 on it is a button (D18): Admin · Server > **Roll back to v8.4.0**. The updater on ASAPSV1 must be the copy that understands `rollback-requested` (copied once, before v9.0.0 is installed; DEPLOY.md); with an older updater the hub says the request was not picked up and changes nothing.

## 21. Open questions (phase 0 and Ryan)

1. Does this ChemStation build serve DDE, and what is GC-2's `_DDEOnline` name?
2. Which variable sets the vial for `RunMethod` on this ALS? How does ChemStation show a vial that was not found?
3. Which command is behind Run Control's Abort?
4. Where does the ANDI CDF export land relative to the `.D` folder, and what file name does it get? Are names like `GC2_R000417` allowed?
5. Does LEM's `last_qc_value` include `correction`? (The pairing check records which form matched.)
6. Does LabCore's `/api/samples` need a sign-in? Which test names are "D2887" in LabVision?
7. Does the GC-1 PC run the same ChemStation revision?
8. Does ChemStation report NOTREADY (not STANDBY) while the oven cools, as §4's wait rule assumes?

### Phase 0 findings (2026-12-03, GC-2)

From the GC-2 PC's phase 0 report and the coordinator's reading of its HPCORELOG.

- **Reading ChemStation over DDE crashes it.** v9.0.0's probe (normal user, ChemStation open and idle) connected; its first request, SYSTEM `Topics`, timed out (`DMLERR_DATAACKTIMEOUT`, 0x4002) and every later one found no server: ChemMain.exe 1.167.13.0 had died with an access violation (c0000005, fault module unknown, offset 0x83EC8B55, i.e. the x86 prologue bytes `55 8B EC 83` used as an address). Reproduced twice (10:41, 11:00); HPCORELOG has nothing between 10:33:44 and the restart at 10:41:47. Suspects (untested): the Unicode client (`DdeInitializeW`) against an ANSI-era DDE server; the SYSTEM `Topics` request itself. Suggested next test, supervised and with no sequence loaded: an ANSI (`DdeInitializeA`) client that reads only `CPNOWAIT` `ACQSTATUS$`. About 13 older ChemMain.exe crashes since June 2026 have a different signature (not the probe).
- **v9.0.1 locks the bridge off** until a supervised phase 0 proves a safe reader: the hub refuses `bridge_enabled: true` and any `dde_service` and never sends an agent `enabled: true` (`cs_rules.BRIDGE_LOCKED`); the agent never starts the bridge and `DdeTransport` refuses before `DdeInitializeW` (`chemstation.rules.BRIDGE_LOCKED`); the probe only reads files. The lock persists past a rollback: the hub stores every GC's settings off at start (`cs_status.enforce_bridge_lock`) and tells every GC "off" (even one never saved), each agent writes `chemstation.enabled` false into agent.json, and a rollback to v9.0.0 needs "Roll back anyway" (`rollback_api.bridge_lock_reason`).
- **Service name (Q1):** not in win.ini (GC-2's has no `[PCS]` sections). It is in `C:\Windows\ChemStation.ini` (UTF-16 LE with a BOM), `[PCS,1]`, key `_DDEOnLine` (capital L); `_DDEOffLine=` is empty. It changes at every ChemStation start (`hpcore12856`, then `hpcore23360`): apparently `hpcore<PID>`, so a saved `dde_service` goes stale at the next restart. The bridge's own lookup still reads only win.ini: it must not read ChemStation.ini before the crash is understood.
- **Instrument name:** GC-2's ChemStation calls it **`D7096`** (`InstName`). The hub sends the GC's display name unless `cs_inst_name` is set, so run setup item 2 will offer "Use 'D7096'".
- **Paths (`[PCS,1]`):** `_SEQPATH$=C:\CHEM32\1\SEQUENCE\`, `_METHPATH$=C:\Chem32\1\METHODS\`, `_DATAPATH$=C:\Chem32\1\DATA\`. After a restart ChemStation loads `_SEQFILE$` (`DEF_GC1.S`).
- **CDF (Q4, where):** inside each run's `.D` folder, named after it (`049F4901.D\049F4901.CDF`), written about 2 min after the run's report and about 13 min after injection. Whether names like `GC2_R000417` are allowed is still open.
- **Revision (Q7, GC-2's side):** ChemStation B.04.03-SP1 [87] (ChemStation.ini `REV=B.04.03`); Agilent 6890, firmware A.03.08.
- **States (Q8), from HPCORELOG's AcqSetNewAcqCpStatus, 2026-11-26 to 12-03:** per run RUN about 11.6 min, POSTRUN about 2 min, PRERUN (seconds), NOTREADY about 5.2 min (the oven cooling), PRERUN about 1.7 min, then RUN. Counts: PRERUN 161, NOTREADY 86, RUN 74, POSTRUN 74, STANDBY **0**. So NOTREADY while the oven cools (yes), and **PRERUN means ready when idle**: after the sequence ended (10:33:44) ChemStation sat in PRERUN, idle and ready, until the crash.
- **Must fix before the bridge is unlocked (not changed in v9.0.1):** the poller's `not_ready()` treats PRERUN with `_MethodOn` 0 as "idle and not ready" (§4's wait rule), so the runner would raise a false "stuck" event `stuck_minutes` (10) after every sequence; and run-vial's precondition starts a vial only at STANDBY (`run_started` checks it left STANDBY), which GC-2's log never showed. Confirm what `ACQSTATUS$` itself reads when idle once a safe reader exists (the log's names may differ from the DDE variable's).

## 22. Later

- **Camera** (D16): an optional camera on the GC PC (tray or autosampler view). The agent would send a still at each run start and on a run problem, and on request; the run page would show the latest beside the tray. Off by default; a separate agent setting; stored under the data folder with a retention limit.
- **Method snapshots and diffs** (bridge spec phase 1; deferred from v9.0.0 as nothing asked for them now): hash the method folder on a SaveMethod hook, show what changed (the Sept 16 split-ratio case).
- Method settings in snapshots once phase 0 finds where they live in the method folder.

## 23. LEM down: vet results in batches (D19)

**Why.** LEM reads each GC's results and is where the lab sees whether the QC is in. When LEM stops reading a GC (on 2026-12-03 both GC modules had been stopped since Nov 30), results still reach the hub, but nobody has LEM's view of them. The hub then holds that GC's new results until a person has looked at a batch and approved it.

**On and off (per GC).**
- *Automatic on:* the hub's LEM check (every 60 s, `lem_machines` fetch rules) sees the GC's LEM machine's `last_poll` more than 30 min old, or, for 30 min, LEM unreachable, the machine not in LEM's list, or listed with no `last_poll`. LEM's `live` flag is not used (false on every machine while LEM's live road is dark; a flag that comes and goes would flap vetting; lane W review). `since` = LEM's `last_poll` when known (else when the hub first saw the problem); `by` = "LEM check".
- *Manual:* an admin turns vetting on (with a reason) or off for a GC on its Run setup / instrument page.
- *Automatic off:* only when LEM is reading the GC again (its `last_poll` at most 5 min old; between 5 and 30 min nothing changes) **and** no result of that GC is waiting for approval, and only for a vetting the check turned on. Turning it off by hand never approves anything already held.
- Every on/off is an `instrument_events` row (`vetting_on`, `vetting_off`); every change of state is an alert (ntfy `high`, panel): "GC-2: LEM isn't reading it. New results wait for approval in the hub." Only the same alert again for a GC within 30 min is dropped.

**What is held.** A sample of that GC that becomes final while vetting is on, or whose injection time is at or after `since`, gets `samples.vetting_hold = 1` (set in the transaction that makes it final, never later than the export decision). The export gate becomes `status='final' AND (backfill=0 OR released_at IS NOT NULL) AND (vetting_hold=0 OR vetted_at IS NOT NULL)` (`store.GATE_SQL`, the one definition): held results write no export row and can't be uploaded to QBench (the existing gate refusal says "Waiting for approval: LEM was down"). Results that went out before the hub noticed are listed ("sent before vetting turned on") but can't be pulled back. Blanks and QC samples are held too (they are results), and their approval is part of the batch.

**Batches, however the GC ran** (Ryan, 2026-12-03): a sequence started by hand at ChemStation (the old way) and a hub sequence are batched the same way: by the QC run before them on that GC, linked to a hub sequence or not (the batch names the hub sequence when there is one).

**Batches.** The Vetting page (`/vetting`, linked from the sidebar while anything waits, from the GC's pages and from the alert) lists each GC's held samples in injection order, grouped by the QC run that covers them (the nearest QC sample before them on that GC). Each batch shows that QC's result, its cuts against LEM's last known limits and the hub's verdict when there is one (pass, fail, not judged and why), and its samples (Lab ID, injection time, status, flags, a link to each). **Approve batch** opens a pop-up: what is being approved (the GC, the QC and its result, the samples), a **required explanation comment** (3–500 characters), and the owner, which is the **signed-in account, logged automatically** (no shared admin password; a session without a named person can't approve and is told to sign in with its own account). If the batch's QC failed or wasn't judged, the pop-up says so in red and needs a tick: "I've checked these results although the QC failed / wasn't judged". Confirming writes one `vetting_approvals` record (who, when, comment, the samples, the QC and its outcome) and sets `vetted_at`/`vetted_by`/`vetting_approval_id` on every sample of the batch in one transaction, then appends their export rows (as a backfill release does) so they go out. Single samples can be approved the same way. Each sample's page shows its approval (who, when, comment). Logged as `vetting_approved`.

**Review rulings (lane W review, 2026-12-03).** "Reading" means LEM polled the GC in the last 30 min (LEM's `live` flag is false whenever its live road is dark, so it is not used); a machine missing from LEM's list counts as LEM unreachable, with the same 30-min grace; on/off alerts at most once per GC per 30 min. Only a final result with nothing queued can be approved. While vetting is on, any new revision of an approved result (a reprocess or a replaced CDF) is held again: its values changed. Imported history follows the same hold rule. A batch's QC counts as no QC (red warning, override tick) when it was injected more than 24 h before the batch's first sample or a calibration was saved after it. The Roll back confirmation lists results waiting for approval. The on/off switch is on the Vetting page, each GC's Run setup page and its instrument page; the sidebar always links to Vetting.

**Safety and rollback.** Approval never changes a result or a QC verdict. Rolling back to v8.4.0 while results are held: v8.4.0 has no vetting gate, so it would send them out on its next export; DEPLOY.md says to approve or keep the hub on v9 while anything is held.


## 24. v9.1: read ChemStation's own log instead of DDE (2026-12-03)

**Why.** Phase 0 on GC-2 showed that asking ChemStation anything over DDE can crash it (§9 findings; DDE stays locked as in v9.0.1). ChemStation already writes every state change, in real time, to its own log. Reading that file gives the hub the same status with **no risk to ChemStation**: nothing is ever sent to it. Ryan approved this on 2026-12-03 ("verify and run TDD on GC-2 PC").

**The file.** `<_INSTPATH$>TEMP\HPCORELOG-ONLINE.TXT`, where `_INSTPATH$` comes from `C:\Windows\ChemStation.ini` `[PCS,<n>]` (`C:\Chem32\1\` on GC-2); the fallback is `C:\Chem32\<n>\TEMP\`. It is UTF-16 LE with a BOM and CRLF line ends. Each line is `Instr <n>[YYYY-MM-DD HH:MM:SS.mmm]: <MODULE>: <text>` in the PC's local time; some continuation lines have no prefix. At about 100 MB ChemStation renames it to `HPCORELOG-ONLINE.TXT.bakYYYYMMDD-HHMM` and starts a new one. A ChemStation that is open but idle writes nothing, so silence is not a fault.

**Reading rules (safety).**
- Read only. Open the file for each read with `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` (CreateFileW) and close it straight away. Never hold it open: ChemStation renames it at rotation.
- Never send anything to ChemStation. No DDE, no messages to its windows, no macros. DDE stays locked for everything, control included.
- At most 2 MB read per poll; a poll every 2 s.
- At start, read only the tail (the last 2 MB, extended back to at most 8 MB until a state line and a `_SEQUENCEON` line are found) to learn the current state. Lines from before the start raise no events.
- Rotation: the file is now smaller than the saved offset, or its first line changed. Finish the newest `.bak` from the old offset (when it is at least that long), then read the new file from the start.
- Offsets stay even (UTF-16); a line is used only once its CRLF has arrived.

**What it reads.**

| Log text | Meaning |
|---|---|
| `ACQ: AcqSetNewAcqCpStatus: <STATE>` | `acq_status` (RUN, POSTRUN, PRERUN, NOTREADY, INITIALIZING, ERROR, POWEROFF, RAWDATA, …) |
| `Get _SEQUENCEON==1.000000` / `==0.000000` | `sequence_on` |
| `AcqSetNewAcqCpStatus: RUN` | an injection (the run started). `AcqSendIniInjMsg … InjNum=<n>` and `ACQ_STA_INJECTOR` are not: ChemStation logs them at start-up (GC-2, 2026-12-03 17:15:14, no run) and while it loads a method |
| `szVial for LBK entry = Vial <n>` | the vial of the run starting |
| `MTH: StartStateMachine, load Data … file <path>\<name>.D\RUN.M\` | `data_file` (the run's `.D` folder) |
| `WM_MethodStored success: <name>.M` | `method` |
| `SEQ: … WMU_SEQ_ENDSEQUENCE`, `HandleEndPostSequence`; `bStopReq=1` | sequence ended; stopped by a person |
| `TOP: entering application's message loop` | ChemStation started |

**ChemStation running.** Every 30 s the agent checks the Windows process list for `ChemMain.exe` (no handle to the process, nothing sent to it). If it disappears, the agent raises `cs-closed`. The detail says "closed unexpectedly" when the log has no normal shutdown lines just before. On 2026-12-03 GC-2's ChemStation stayed down from the 11:00 crash on, and nothing told anyone.

**States and stuck rules.** These are measured on GC-2 from 2026-06-09 to 2026-12-03: 988 runs, from its `.bak` logs. (Corrected in the v9.1.0 build: the first table counted a state as "during a sequence" from the last `_SEQUENCEON` read, which for two long idle periods was the next sequence's; the figures below count only time while a sequence was on, from `HandleGMStart` to `HandleEndPostSequence`.)

| State, during a sequence | Normal (median / p99 / max seen) | Stuck when longer than |
|---|---|---|
| RUN | 11.6 / 14.5 / 14.5 min | 25 min |
| POSTRUN | 2.0 / 2.0 / 2.0 min | 10 min |
| NOTREADY (the oven cooling) | 5.2 / 6.1 min; at most 34 min (2026-06-29) | 15 min |
| PRERUN (waiting to inject) | 0.1 / 1.9 min; at most 143 min (2026-10-26) | `stuck_minutes` (default 10) |
| A run aborted by an instrument error | `ACQ_RUNREPLY_SEVEREERROR`, then (in a sequence) `HandleSeqRunDone RC_ERROR, bStopReq=1`: the sequence stops | an `error` at once (19 in six months, 17 in a sequence) |

- With no sequence on, PRERUN means **Ready** (idle) and NOTREADY means idle and not ready. Neither is ever "stuck".
- ERROR lasting over 1 minute is an `error` event. The brief `ERROR_NOERROR` blips seen around every state change are not.
- A run aborted by an instrument error is an `error` event: "A run was stopped by an instrument error (vial 37); the sequence stopped". Its lines (and aborts less than a minute apart) count once. A run a person stopped at the PC (Stop, then `RC_ERROR`) is an `error` worded "A run was stopped at the PC …", which the hub keeps without an alert.
- The 2026-09-25 and 2026-11-05 periods the first table showed were idle: on 11-05 the sequence ended normally at 06:25:59 (`bStopReq=1` after the last vial) and ChemStation sat ready; on 09-25 no sequence ran: a person had stopped it on 09-23 at 10:21:44 (it ended at 10:21:55, `WMU_SEQ_SEQFINISHED` at 10:21:56) and a run the method had armed sat in PRERUN, then NOTREADY; at 01:28:08 an instrument error (`ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE`) aborted that run, ChemStation logged `WMU_MTH_METHDONE, No Seq On`, and its sequence engine logged a second `HandleSeqRunDone RC_ERROR, bStopReq=1` and end (still holding the 09-23 stop request). The GC then sat idle 111 h. Neither period is stuck; 09-25 is an aborted run with no sequence ("A run was stopped by an instrument error", no "the sequence stopped").
- "The sequence stopped" is said only while a sequence is on, and the vial is the run in progress's (cleared at a sequence's start and end and at each run's start). `SeqStartMethodRun … normal seq found run` and `HandleSeqDoNext, iSelectRunVial=n` (n ≥ 1) are logged only by a running sequence, so they turn it on when no `_SEQUENCEON==1` or `HandleGMStart` line was seen; `HandleSeqRunDone` is not such a sign (09-25 logs one with no sequence).
- One alert per occurrence.
- This replaces the DDE poller's `not_ready()` rule, which would have raised a false "stuck" after every sequence.

**Heartbeat block.**
- Same `BLOCK_KEYS` and event kinds as §5, so the hub's run page, alerts, ETA, rack and QC linking work unchanged.
- `bridge: "ok"` while reading; `service: "log"`; `cp_status: null`.
- `method_on` is 1 in RUN/POSTRUN/INJECTING, or in PRERUN/NOTREADY with a sequence on; otherwise 0.
- `inst_name` comes from ChemStation.ini's `InstName`.
- A missing file reports `bridge: "no-chemstation"` with detail "ChemStation's log isn't there".

**Settings and rollback.**
- A new per-GC setting, `log_bridge` (bool, default off), reaches the agent as `cs_config.log_enabled` (agent.json `chemstation.log_enabled`).
- `bridge_enabled`, `enabled` and `dde_service` stay locked off. So a rollback to v9.0.x can never start DDE: v9.0.x hubs ignore `log_bridge` in a stored row, and v9.0.x agents ignore `log_enabled`. Tests pin both.
- Run setup item 1 becomes the "Read ChemStation's log" switch. It is done when the setting is on and a fresh heartbeat says `bridge: "ok"`.
- Remote control (run vial, abort, item 9) stays locked: phase 0 for control is not done.

**Verification on GC-2** (through HomeLink, read-only):
1. The agent's test suite on real Windows, in a venv in the HomeLink folder.
2. The reader over GC-2's real logs: the current file and both `.bak`s. Replaying six months must raise only stuck periods during a sequence, nothing while idle, and every aborted run (25 aborted runs: 19 by an instrument error, 6 stopped at the PC); the pinned list is in the replay result below.
3. A rename of a log file while the reader polls it succeeds on Windows.

Fixtures are cut from GC-2's logs with sample and data-file names replaced.

**Replay result (v9.1.0 build).** Replaying GC-2's three files (2026-06-09 to 2026-12-03 11:00) through the rules above (`tests/agent/test_cs_corelog_real.py`, `python -m gc_agent.chemstation.corelog --replay … --events`) raises 25 aborted runs (`error`; 19 by an instrument error, 17 of them ending a running sequence and 2 with none on (09-25 01:28 and 10-28 14:42, "No Seq On"), and 6 stopped at the PC; `tests/agent/test_cs_corelog_real.py` lists them) and 7 stuck events, every one during a sequence: 2026-06-29 14:24 NOTREADY, 09-21 18:55 NOTREADY (sequences started while the GC was not ready), 10-05 15:02 PRERUN (a sequence whose end never finished; ChemStation sat until it was killed at 15:47), and 10-26 13:35 NOTREADY, 14:05 NOTREADY, 14:18 PRERUN, 14:33 PRERUN (that day's troubleshooting); no ERROR state lasted a minute; 7 unexpected closes, each found at the next start and timed at the session's last log line (06-10 09:45, 06-29 14:43, 10-05 15:47, 10-26 10:33, 13:48, 16:44, 12-03 10:33) and 18 normal ones. **The two periods the first table named (2026-09-25 NOTREADY, 2026-11-05 PRERUN) were idle and are not stuck:** on 11-05 the sequence finished at 06:26:11 and ChemStation sat ready (PRERUN, `_SEQUENCEON==0`) until a new sequence started on 11-10 15:32; on 09-25 no sequence ran (stopped by a person on 09-23 10:21; the 01:28 abort is of a run left armed, "No Seq On", as above). The stats script behind the table read `_SEQUENCEON` at the end of each period (its sort put the next sequence's same-millisecond `_SEQUENCEON==1` before the state line), so it counted both as "during a sequence". The replay also showed two marker rules: a close counts only after `WM_TOP_BYE` or `WM_CLOSE … ClosePhx` (other PHOENIX windows log "end of PHOENIX Toplevel" while the online session runs on), and a `_SEQUENCEON==1` logged right after `HandleEndPostSequence` is stale (ignored until the next sequence starts). Many "ChemStation was closed" closes sit at Windows crash reports (`AppCrash_ChemMain.exe_*` in WER's ReportArchive, e.g. 06-17 14:40, 08-12 11:19 and 11:21, 10-08 14:51, 10-26 10:47 and 17:05): ChemStation crashed while closing. The live agent therefore lets the process check word a close: when ChemMain.exe is gone it lists (only lists) `%ProgramData%\Microsoft\Windows\WER\ReportArchive` and `ReportQueue` for an `AppCrash_ChemMain.exe_*` folder newer than its last sighting and says **"ChemStation crashed"** (alert `cs-crashed`), else "was closed" or "closed unexpectedly". A replay has no process list or WER and keeps the log's words.

**Release.** v9.1.0 (MINOR). GC-1 may not write this log: its block then says so, and nothing else changes.

## 25. v9.2: one Setup per GC (2026-12-04)

**Why.** By v9.1 each GC page showed two setups side by side: the 8-step Setup guide ("Setup complete", "Open the setup guide") and the 10-item Run setup ("Run setup 0 of 10"). The second count includes items that can't be done while remote control is locked. Ryan: "make it unified … integrate it better". There must be one Setup per GC, with one entry point and one progress line, and its counts include only what can be done now.

**One page, three parts.** The setup page (`/setup?instrument=<id>`) is the only setup page. `/instruments/<id>/run-setup` redirects to `/setup?instrument=<id>#live`.

| Part | Contents | Progress shown |
|---|---|---|
| 1. **Results** (`#results`) | the 8 steps of `setup_state` (create … first result), as today | "Done" or "Step N of 8: <next step>" |
| 2. **Live status and alerts** (`#live`) | run setup items 1, 2, 3, 5, 6, reworded for the log bridge: "Read ChemStation's log" (the switch), "ChemStation's log found", "Status shows right on the Run page", "QC check paired with LEM", "Alerts set up" | "N of 5 done: <next item>" |
| 3. **Run from the hub** (`#control`) | items 4, 7, 8, 9, 10 (tray and vials, a week watched, allowed at the PC, each control tried, remote control on) | while the DDE lock holds: "Not available yet". Shown collapsed with the reason in one line, never counted, never the "next step" |

- Part 2 is available once part 1's agent has checked in; before that it shows one line, "After the agent checks in (part 1)", and isn't counted.
- Item rules, actions, who-can-do-what and the server-side gates are unchanged: this is a merge of the two pages, not new rules.

**Everywhere else says the same thing.** One pure function (`ui_logic`) builds the summary from `/api/instruments/<id>/setup` and `/api/instruments/<id>/run-setup`: the parts with their status, the next thing to do, and an overall line. Every surface uses it:
- **The GC page:** one **Setup** card listing the three parts with their status lines, and one button, "Continue setup" (to the next item's anchor) or "Open setup" when nothing available is left. The "Setup complete" card title, the "Open the setup guide" button and the "Run setup N of 10" button are gone. The **Run** button stays.
- **The sidebar's Setup item:** names the GC and what's left ("GC-2 · Live status: 3 left"). It shows while any GC has an available part unfinished, as the Setup guide item does today.
- **The Instruments cards:** use the same overall line.
- **The run page:** the link that went to Run setup now goes to `#live`.

**Release.** v9.2.0 (MINOR: pages only; no change to rules, data or the agent). Screenshots in both themes at 1440 and 390 px of the GC page, the setup page (each part) and the sidebar. They are checked before release.

**Build notes (v9.2.0).**
- *Display, not rules.* `run_setup.checklist` adds `view` (`run_setup_rules.view`): the log's state, `found` (item 2 without the name match), `names_match`, `reads` (item 3 on `found`), the QC pairing counts and suggested pairs, the LEM machine's cached title. Part 2's "ChemStation's log found" is done on `found`; the name match is its own line in part 3 ("ChemStation's name for GC-2 matches the hub's", with Use '<name>'). `control_gate`, `CONTROL_ITEMS` and the trial still need item 2 with the names matching (pinned by a test).
- *Every surface from one summary.* Each `/api/instruments` row carries `run_setup` (`run_setup.brief`: items' done, `bridge_locked`, `view`; cached, never fetching LEM), so the sidebar, the cards and the GC page need no request of their own.
- *Plain steps (Ryan, 2026-12-04, on the live page).* A line that ticks itself says exactly what makes it tick and how ("Nothing to click. Run anything on GC-2 the usual way in ChemStation (the QC sample is a good choice). This ticks itself a few minutes after that run finishes (a run takes about 12 minutes).") with the live state; it is marked "Nothing to do · waiting", never like a missed step, and says what can be done meanwhile ("Meanwhile you can do items 4 and 5.", from the lines' real `blocked_by`). The next line a person can do is highlighted with the primary button, and "Continue setup" goes there. Item 5 gives its actions in order (the LEM machine, then each pairing from the hub's pairing data); item 6: "In Settings → Alerts: choose a topic, subscribe to it in the ntfy app on your phone, then press Send test." No step names a QC sample ("AF26 rotates"): it says "the QC sample".
- The run setup page's vetting switch moves to the setup page's top bar (for `?instrument=`). The run page's gate names the setup line that holds control and links to it.
- *QC pairing by value (fix, Ryan: "step 5 won't progress").* LEM's `last_qc_at` is when LabStation read the line, not the injection (GC-2, 2026-12-04: AF26 injected 11:55:22, read 12:19:53), so the ±60 s window never found the hub's row and the pairing stayed "unknown". `qc_check._hub_row` now picks the written line by LEM's values (§9, "The pairing check"; a held run, never written, drops out; a weekend's approval counts by when it was written); the QC verdict never used that window (it judges the run's own results). **What this enables:** the pairing now works in production, so the hub records which form (corrected or raw) each QC test matched (`cs_pairing:<iid>`) and judges every later QC with it (`qc_check.forms_for` → `qc_gate.judge`), as §9 always intended. With LEM's corrections on the GCs at zero today both forms are the same number, so no verdict changes. It stays v9.2.0 (MINOR): designed behaviour now runs; no result is recalculated or rewritten.

## 26. v9.3: alerts through Chrome's own notifications, not ntfy (2026-12-04)

**Ryan's decisions:** "use chromes built in notification system instead of ntfy". Alerts reach a device **even when no hub tab is open** (Web Push), and **ntfy is removed**.

**What stays.**
- `alerts.enqueue`, `alerts_text.compose` (no Lab IDs or customer names, ever), the `alert_outbox` (dedupe key: at most once per problem), the bell panel.
- Which alerts are on: the per-alert switches, admin-only, as today.
- Only the transport changes, from the ntfy Sender to a Web Push Sender.

**Devices.**
- A signed-in person turns alerts on for the device they are using, in **Settings → Alerts → "Alerts on this computer/phone"**.
- The page asks Chrome for permission and registers the hub's service worker (`/sw.js`, scope `/`). It sends the push subscription (endpoint and keys) to `POST /api/push/subscribe`, which needs a session, passes the cross-site guard, is JSON and is at most 64 KiB.
- Each subscription is stored with the signed-in name, a short device label (browser and OS from the user agent, editable), when it was added, when it last received an alert, and its last error.
- "Send a test to this device" sends a real push to that one device.
- The page lists the person's own devices. An admin sees and can remove every device.
- A push service answer of 404/410 removes that subscription; other failures retry with backoff, and the device shows "last error".
- Every device gets every alert that is switched on.

**Server.**
- A VAPID key pair is made once and stored in the store (`settings_kv`).
- The public key is served at `GET /api/push/key` (session). The private key never leaves the store, is redacted from the diagnostics bundle, and is never logged.
- Payloads are encrypted per RFC 8291 (aes128gcm) and signed per RFC 8292 (VAPID, ES256), with a vetted, pinned library. The push request has a hard timeout and goes to the subscription's endpoint only (an https push service; never this machine or a LAN address).
- The payload is `{title, body, tag, url, urgent}`. `tag` is the dedupe key, so a repeat replaces the earlier one on the screen. `url` is a hub path that opens the GC's run or vetting page. `urgent` alerts stay on screen until clicked (`requireInteraction`).

**Service worker** (`static` via a root route, `Service-Worker-Allowed: /`):
- `push` → `showNotification(title, {body, tag, data: {url}, requireInteraction: urgent, icon})`.
- `notificationclick` → focus an open hub tab or open `url`.
- It caches nothing and never intercepts fetches.

**Where it works.**
- Desktop Chrome and Edge on any computer: alerts arrive whenever the browser runs. Android Chrome works the same.
- iPhone and iPad: only after the hub is added to the Home Screen from Safari. The page detects this case and says so, and the hub serves a web app manifest for it.
- Push needs https: the LAN address (`http://asapsv1:5560`) can't turn alerts on, and the page says "Open https://gc.asaplabs.net to turn on alerts".

**ntfy removed.**
- The ntfy Sender, its settings (server/topic/token), its UI and `NTFY_URL` go.
- The per-alert switches move to a new key, `alerts_events`, copied once from `alerts_ntfy.events`. The `alerts_ntfy` row is left untouched, so a rollback to v9.2 keeps its settings.
- Setup part 2's "Alerts set up" is done when at least one device has alerts on and a test reached it. It says: "Turn alerts on for this computer or phone in Settings → Alerts, then Send test."

**Release.** v9.3.0 (MINOR: no results or rules change). Release notes say plainly that ntfy is gone and how to turn alerts on.

**Also in v9.3 (Ryan, 2026-12-04: "default methods isn't populating"; "turn on remote control isn't showing" in the GC PC's tray).**
- **Method list without DDE:** the log bridge sends the method inventory (the same `poller.list_methods`, a read-only folder listing). It lists the `_METHPATH$` folder from `ChemStation.ini` `[PCS,<n>]`, falling back to `<_INSTPATH$>METHODS\`, at start and every 10 minutes. So the setup page's Default method and the run builder's method choices fill again. On GC-2 the hub had 0 methods on file.
- **The tray's "Allow remote control":** while remote control is locked, the item is shown greyed out as "Remote control: locked (not available yet)", instead of hidden. Once unlocked it behaves as before.

**Build notes (v9.3.0).**
- *Library.* `http-ece` 1.2.1 (RFC 8291/8188), vendored as `http_ece.py` (an sdist only on PyPI; review: a release install builds nothing), and `py-vapid` 1.9.6 (RFC 8292), pinned: Mozilla's web-push-libs; pywebpush is these two plus a `requests` call, which the hub makes itself under its own rules (`push.post`). The encryption matches RFC 8291's example byte for byte.
- *One request.* https to a public DNS name on port 443 only; every address the name resolves to must be public, and the connection goes to the address that was checked (TLS verified against the name), so DNS rebinding can't turn it inward; no redirects; 8 s hard deadline. Errors never carry the endpoint.
- *Per device, per alert.* `alert_outbox.devices` (schema v6, JSON) keeps each device's outcome for the alert, so a retry goes only to the devices still failing (never twice to one that got it), and a device added after an alert's first try waits for the next alert. A device down in a pass is skipped for the rest of that pass (a pass is bounded by one deadline per device).
- *"A test reached it"* is what Web Push can tell the hub: the device's push service accepted the test (2xx). The page also says to look for it on the device.
- *Open routes.* `/sw.js` and `/manifest.webmanifest` need no session: browsers fetch a manifest without cookies and keep checking a worker for updates after a session ends; neither holds anything secret.
- *Owner.* A device belongs to whoever turned it on last in that browser; anyone holding the endpoint (that browser) can turn it off. Every device gets every alert, so ownership only decides who manages it. At most 10 devices a person, 200 in all.
- *Icons.* The favicon, rendered to PNG (192, 512, a square 180 for iOS, a 96 white badge for Android) by `tools/render_icons.py`.
- *The phone.* Settings → Alerts has a QR code to its own page on the hub's https address (the vendored qrcode-generator kept from v9.0's ntfy page).

## 27. v9.4: remote control through ChemStation's command line, no DDE (2026-12-04)

**Why.** Ryan: "run the commands on the GC-2 … we don't need DDE". Proved on GC-2 on 2026-12-04 at 17:14, through HomeLink:
- `Print "GC Hub test", _InstName$, ACQSTATUS$` was typed into ChemStation's **command line** (the box at the bottom of its window; `CmdLine ON|OFF`) and Enter pressed.
- The message line answered "GC Hub test D7096 PRERUN". No crash.

ChemStation documents the command line as the place to type any command, as an analyst does. Remote control uses it instead of DDE. DDE stays locked for good.

**Transport (agent, on the GC PC; no HomeLink, no DDE).**
- The agent finds ChemStation's main window (owned by `ChemMain.exe`, title `<InstName> (online): …`) and its command-line edit control, by window class/ID found on GC-2 during phase 0, never by screen coordinates.
- It sets the box's text (`WM_SETTEXT`) and sends Enter to that control (`WM_KEYDOWN`/`WM_CHAR` VK_RETURN to the control itself). Focus is never taken from the person using the PC.
- It reads the answer from the message line (the status bar's text, `WM_GETTEXT`/`SB_GETTEXT`) when a command prints one, and from ChemStation's log for state (§24).
- One command at a time. The agent waits for the log or the message line to show the effect before the next, with a timeout and no retry storm.
- If the command line is off, the agent turns it on with `CmdLine ON` only through the same box. If the box can't be found, the agent refuses with a plain reason.

**Allowlist** (the agent builds every command itself from validated fields; the hub never sends command text, as §0 always said):

| Op | Commands |
|---|---|
| read | `Print <allowlisted variable>` (`ACQSTATUS$`, `_SequenceOn`, `_MethFile$`, `_InstName$`, …) |
| write sequence | `DelTabRow`/`InsTabRow`/`SetTabVal`/`SetTabText` on `_SEQUENCE[1]`, `"SeqTable1"`, columns `Vial`, `SampleName`, `Method`, `Inj`, `SampleType`, `DataFile`, `Comment` (names read from GC-2's `DEF_GC1.S`, to be confirmed with read-only `TabVal`/`TabText` in phase 0) |
| run | `RunSequence` |
| hub pause | `PauseSequence` (ChemStation pauses after the current run), then `StopMethod` once that run ended (revised in the build: the QC hold is the block's end, below) |
| abort | `StopMethod`, only while ChemStation runs a block of the hub's (revised in the build) |
| method | `LoadMethod <path>, <name>` (only names from the method list, §26) |

Text values (sample names) are validated against the run-builder rules and quoted/escaped for ChemStation's macro language. No other command can be sent.

**How the hub's sequences run.**
- **Revised in the build (the coordinator's ruling after the blind review: blocks, as D17's lease).** ChemStation's table only ever holds a block: the go run and the runs after it up to and including the next QC.
- "Start" writes the block into ChemStation's sequence table, row by row, then reads it back and compares. Any difference means stop and say so. Then `RunSequence`.
- **QC hold:** ChemStation stops by itself after the block's QC (the table ends there), with or without the agent or the hub. The agent then asks the hub; a go (the QC passed) writes the next block into the idle table; a fail starts nothing, and QC only follows (§11). There is no pause at the QC and no `ResumeSequence`.
- **The hub's Pause:** `PauseSequence` while a run is in progress, then `StopMethod` once it ended; the rest of the block comes back as the next block. **Abort:** `StopMethod`, only while ChemStation runs a block of the hub's.
- The person can always use ChemStation directly. The log shows it, as now.

**Phase 0 for this transport** (on GC-2, idle, someone aware; read-only first):
1. Find the window and its controls.
2. Read the current sequence table back (not one command: tens to hundreds of readback commands, so only on an idle GC).
3. Write a 2-line test table (vial 1 Blank, vial 2 QC sample) and read it back, without running it (the lab's table is kept first).
4. With someone at the GC and vials loaded (revised in the build): run the 2-line test block and see ChemStation stop by itself after it; then start it again and `StopMethod` during the blank, see it stop with vial 2 never run; then put the lab's table back.

Each step runs from the Setup page's part 3 (or the CLI at the PC) and is recorded only from the agent's own report. Remote control unlocks per GC only after all four.

**Release.** v9.4.0. Until phase 0 for this transport passes on a GC, control on it stays locked, as now.

**Phase 0 for the command line (GC-2, 2026-12-04, read-only commands only):**
- **The window:** ChemStation's main window is .NET WinForms: class `WindowsForms10.Window.8.app.0.<hash>`, title `D7096 (online): Method and Run Control `, owned by `ChemMain.exe`. It has 241 child windows.
- **The command-line box:** the only visible `WindowsForms10.EDIT.app.0.<hash>` in the window's bottom 60 px that is wider than 800 px (rect 9,995–1911,1009 on a 1920×1048 window). Its parents are `Window.b` → `Window.8` (bottom panel, 990–1040) → the main window.
- **The message line:** the `Window.8` strip below it (1016–1040). WM_GETTEXT returns '' for it (WinForms draws the text), so **answers are read back through a file** (ChemStation's macro file commands) or from the log, never from the screen.
- **The proof:** `WM_SETTEXT` of `Print "GC Hub agent test", _InstName$, ACQSTATUS$` into the box, then `PostMessage` WM_KEYDOWN/WM_CHAR/WM_KEYUP VK_RETURN to the box (no focus, no mouse). The message line showed "GC Hub agent test D7096 PRERUN", and the box cleared. No crash.
- There are also 12 `CpWndClass` and 12 `CpDDEWndClass` windows (ChemStation's command processors and their DDE windows); never message those.

**Build notes (v9.4.0, after the blind review).**
- *Blocks* (the coordinator's ruling): `gate.table` stops after the first QC (a QC go runs alone) and the agent cuts a hub's table there too; ChemStation's table never holds a run past an unjudged QC and stops by itself after it. When the log shows the sequence off the agent asks `/next`; a go writes the next block into the idle table (read back, compared) and types `RunSequence`. The pause-at-QC/settle/resume path is gone. The hub's Pause: `PauseSequence` while a run is on, then `StopMethod` once it ended. A restarted agent reports what it missed as unknown and stops ChemStation's block after the run in progress. A block's runs are leased (their reports are accepted); a hold unleases them; a run that never started keeps its data file name.
- *Allowlist* (`cmdbuild`): `RunSequence`, `PauseSequence`, `ResumeSequence` (CLI only), `StopMethod`, `CmdLine ON`, `LoadMethod _MethPath$, "<M>.M"` (built, unused), `DelTabRow _SEQUENCE[1], "SeqTable1", -1`, `InsTabRow …`, `SetTabVal`/`SetTabText` (the hub's fields: strict name/vial/file rules into its own columns; a kept table put back: any column named by `[A-Za-z][A-Za-z0-9_]{0,31}`, numbers `-?\d{1,7}(.\d{1,6})?`, text of letters, digits, space and `_ . , : / ( ) # + % & -`, at most 60), and the readback `Open "<answer file>" For Output As #71…79`, `Print #n, "L<k>", Chr$(9), <expr>, …`, `Print #n, "END <nonce>"`, `Close #n`. Expressions: allowlisted variables (incl. `StartSequenceAllowed()`), `TabHdrVal(_SEQUENCE[1], "SeqTable1|2", "NumberOfRows|NumberOfCol")`, `TabColName$`, `TabColType`, `TabVal`/`TabText$` (row 0 too, reads only), `(TabVal(…) = <number>)` and the probe `(1 = 1|2)`. Strings are quoted per ChemStation's help (QuotationMarksforStrings.htm). Nothing saves a sequence or a method.
- *Columns* by enumeration only (`NumberOfCol`, `TabColName$`, `TabColType`: 99 = none; nothing asked that could fail). GC-2's `DEF_GC1.S` header lists `DataFilename` and `InjVial` (no `Inj`, `DataFile` or `Comment`); the hub's fields go into whichever ChemStation has; SampleType is never written; a fixed-length text column is checked for length first.
- *Readiness* before writing and before every `RunSequence`: the window takes input (no dialog: IsWindowEnabled) and its title names the GC's configured ChemStation name; read back through the file: `StartSequenceAllowed()` 1, `_SequenceOn` 0, `ACQSTATUS$` PRERUN/STANDBY/NOTREADY; the log's own state known and idle; `SeqTable2` empty.
- *A box that didn't clear* (`NotTaken`) is unknown: `RunSequence`, `StopMethod` and `PauseSequence` are followed through the log (started/failed, done/failed, tried again only if the log doesn't show `HandleGMPause PAUSESTATE1`).
- *Consent* is asked before every command (reads too); a readback is capped at 2 minutes; nothing is read or written while the hub has an active sequence on the GC.
- *The lab's table* is kept complete and exact in a new timestamped file (`cs-table-backups/lab-table-<time>.json`) before the test table is written; ChemStation itself confirms each kept number (`(TabVal(…) = v)` prints 1, after `(1 = 1)`/`(1 = 2)` answer 1 and 0); link and internal columns refuse the copy; a kept table not yet put back can't be overwritten (step 2 is refused until it is); it is put back (same checks) after step 4 and on request.
- *GC-2's lines used:* `HandleGMPause PAUSESTATE1` (a pause took), `HandleSeqRunDone … wPaused=1`, `ResumeSequence … wPaused=1` (GC-2 logs `wPaused=0` at every start), `seqcmd_EditSeq … there was an edit collision` (a block edited at the PC is stopped after the run in progress).
- *Unsure until phase 0 on GC-2:* whether a command-line error shows a dialog instead of a message-line error (then the window is disabled and the agent stops typing before the next command, the readback's Close too); whether `(TabVal(…) = v)` prints 1/0 (the probe must answer first); whether float (type 2) columns compare exactly (else step 2 refuses); the file numbers 71–79 (an Open that fails is seen: its fresh file never appears, and nothing more is typed with that number); whether ChemStation makes the file at `Open` (else every readback stops after the Open, nothing runs); whether `RunSequence` honours `DataFilename` (else runs link by name and time, §8); whether `StopMethod` during the blank stops cleanly (step 4 tests it); whether `IsWindowEnabled` is false while ChemStation shows a modal dialog; whether a command-line `RunSequence` logs the start's edit-collision line (step 3 says); whether `StopMethod` between two runs of a sequence stops it (the hub's pause and abort between rows rely on it; 3 tries, then a person).

**Build notes (v9.4.0, round 3: the blind re-review).**
- *Readback* (A1): after `Open` of a fresh nonce file `For Output As #n` (71–79; GC-2's macros use 3–10, 20, 33 and 42) the agent waits up to `OPEN_WAIT_S` (10 s) for the file to exist and only then types `Print #n` and one `Close #n`; a file that never appears means the Open failed, so nothing more is typed with #n, ever (`FileInUse`). A Close always names one of 71–79 (no bare `Close` can be built or typed).
- *Every command* (A2): the window must take input (IsWindowEnabled) and, inside `same_window()` (a readback, a table write, putting the lab's table back, the test table, read-table), be the window and box the first command found; otherwise typing stops at once, the readback's Close too.
- *Read-table* (A3) types tens to hundreds of readback commands, so step 1 and `--read-table` need the log to show ChemStation idle, like every other step.
- *Edit collisions* (B1): GC-2 logs one at the start of 67 of 75 sequences, so a block's baseline is taken when the log first shows the sequence on; step 3 reports whether one followed `RunSequence`.
- *ChemStation's table* (B2, B3): a block is written only into an empty table or one that reads back as exactly the last block the agent wrote (kept in its ledger with the columns' kinds); otherwise the go run is refused ("someone's sequence is in ChemStation's table"), the hub pauses and alerts. A write that fails part-way, or a block that then can't start, is cleared. When a block ends the agent reads the table back and, if it is still exactly the block and ChemStation's own answers right before still say `_SequenceOn` 0 and `StartSequenceAllowed()` 1, types `DelTabRow -1` and reads 0 rows back; an edited table is left for the person.
- *Abort between rows* (B4): allowed while a waiting run of the active sequence is leased into ChemStation's table (the run page enables it, "Stop ChemStation's block now?"); at the GC the next row is reported refused ("aborted from the hub … between the block's runs"), so the hub pauses.
- *Unfinished requests* (B5): the hub ends an accepted request after its op's time (`cs_control.ACCEPTED_FOR`: run-test 4 h, abort-test 2 h, other steps 30 min, abort/wake 15 min) as failed, "unknown: …", and updates the step record; the agent keeps the phase-0 step in hand and a watched abort in its ledger and reports either as "unknown: the agent restarted" when it starts again.
- *StopMethod* (B6): typed again after `STOP_WAIT_S` when the log doesn't show it taking, `STOP_TRIES` (3) times at most for the hub's pause, a drain, an edit or an abort; then the row is reported unknown and nothing more is typed (also after a restart); `busy()` is false once the agent has given up, so the self-update isn't held. An abort's report waits for every try.
- *The lab's table* (B7): put back only over the test table (or, after step 2's write stopped part-way, an empty table or one whose rows are the leading rows of the test table being written: vial, sample name and data file each as written or still ChemStation's initial value) and never twice; anything else is left alone, the GC PC's block says why (`table_note`, shown on Setup part 3: "the lab's table wasn't put back: ChemStation's table has changed since the test table was written") and the kept copy stays; owed and put back by the agent once the log shows ChemStation idle, consent on and no hub sequence, after a test run that didn't start, timed out or failed, a StopMethod not typed (consent off), and a restart with a kept copy not put back.
- *Data files* (B8): each trial run types new names (`GCHUB_<yymmddHHMMSS>_1/_2`) into the test table, read back, then waits `SETTLE_S` for the log before taking its baselines and typing `RunSequence`; steps 3 and 4 report the log's data-file names against the table's; the runner logs a row whose name differs.
- *Tests* (B9, B10): a blank, cal or test after the QC (or a QC go) kills the gate's cut and QC-go-alone mutants; a run the block doesn't have is stopped; the hub's Pause → StopMethod path is tested branch by branch (the `in_run` half of its condition is an equivalent mutant: entering RUN is the injection).

## 28. v9.5: control through a ChemStation macro (2026-12-05)

**Why.** v9.4 found ChemStation's command-line box by where it sits on screen (the one `WindowsForms10.EDIT` box in the window's bottom 60 px). On 2026-12-05 GC-2 ran v9.4.0 under a Splashtop session and Claude computer-use. The display scaling and resolution changed, the box fell outside the strip, and the agent flipped between "ok" and "isn't on" every 30 s. With the box lost, the refusal read "remote control is off at this PC (tray: Allow remote control)" although the tray was on, because `logbridge.cmd_consent` was the tray AND the box. Ryan called the box route "super finicky … a weird workaround" and chose ChemStation's own way: a macro running inside ChemStation. The new route sends **no window messages to ChemStation at all**. DDE stays locked for good (it crashed ChemStation on GC-2).

**This round** delivers the macro (`agent/gc_agent/chemstation/macro/gchub.mac`), the agent's transport (`macrolink.py`), an installer that finds ChemStation by itself (`macroinstall.py`) and the phase-0 kit (`python -m gc_agent.chemstation.macroprobe`). It does **not** switch the product over: the log bridge, the table runner and the hub still use v9.4's command line until phase 0 for the macro passes on GC-2.

**How it works.**
- `gchub.mac` is loaded into ChemStation once (phase 0: a person pastes one line into the command line, which loads the kit's start file, user.mac's own block pointed at the probe copy; after phase 0: `user.mac` loads it at every start). Its start macro `GCHubStart` starts a command processor of its own, `CpStart "GCHUB"`, and hands it the loop, `CpRequest "GCHUB", "GCHubLoop"`. ChemStation's own processor, "CP" (the command line, the menus and the start-up macros), is never blocked. This is Agilent's own pattern: `CORE_OffLnDA.mac` on GC-2 runs its report queue the same way (`CPStart "CP_CTI"`, a `while` loop with `sleep`, `evaluate` of a queued command, and a `CloseApp` hook that ends it).
- The agent and the macro talk only through files in a **mailbox folder**. The agent writes a command file; the macro runs it and writes an answer file. Nothing else crosses.
- `GCHubStart` never starts a second loop: it returns at once when the heartbeat is fresh (under 15 s), or when the GCHUB processor exists and the loop's flag says it runs; a GCHUB processor left idle by an earlier loop is reused. **But loading the file again while a loop is alive replaces every GC Hub macro under it**, which nobody knows how B.04.03 takes (review A2). A loop stuck in a command (a `RunSequence` that never returns) stops beating but is still alive. So the kit's `--stage` refuses while a heartbeat file is there that no newer `stopped.txt` explains, unless ChemStation's log shows it started again after that heartbeat was written (its start line: no process handle), and unless the log shows ChemStation idle. A person pastes only when `--status` says "it stopped: ...", or after a ChemStation restart.
- It never starts in an **offline** ChemStation session (`_Offline` <> 0: no instrument): `GCHubStart` says so and returns, the loop stops at once if started anyway (touching no file: no sweep, no rename, no `stopped.txt`, since the mailbox may be an online session's), the heartbeat carries `_Offline`, and MacroLink refuses a heartbeat that is offline or doesn't say (review B3).

**The mailbox: `%LOCALAPPDATA%\ASAPLabs\gc-agent\cs-mailbox\`** (GC-2: `C:\Users\user\AppData\Local\ASAPLabs\gc-agent\cs-mailbox\`, 56 characters, no spaces).
- It is private to the Windows user that runs both the agent and ChemStation (GC-2: "user"). Only that user and administrators can drop a command file there. The mailbox is a command channel into ChemStation, so it must not be a folder every user of the PC can write to, as `C:\Chem32\1\TEMP` is.
- It is the agent's own folder. The agent creates it, the lab's kept tables already live beside it (`cs-table-backups`), and v9.4's readback files went to its sibling `cs-answers`. ChemStation's `TEMP` folder is ChemStation's: its log is there, it may be cleaned, and it is per instrument.
- The installer writes the path into the installed macro (a short settings block), so nobody types a path. It refuses a mailbox path a macro string can't hold (a quote, a character outside plain ASCII) and says so, rather than guess.
- Condition: ChemStation and the agent run as the same Windows user. Phase 0's first heartbeat proves ChemStation can write there.

**Files in the mailbox** (plain ASCII, CRLF):

| File | Written by | What |
|---|---|---|
| `cmd-NNNNNN.tmp` → `cmd-NNNNNN.txt` | agent | one command file; renamed when complete, so the macro never reads a half-written one |
| `cmd-NNNNNN.run` | macro | the macro's claim: it renames the `.txt` before reading it, so a file is run once |
| `cmd-NNNNNN.done` | macro | the claim, renamed when the answer is written; the agent deletes it |
| `cmd-NNNNNN.gone` | agent or macro | set aside, never run: a file the agent took back (not claimed within 10 s, any error or Ctrl+C while waiting, or an orphan older than 30 s when an agent starts), or one the macro found already there when its loop started (however old: review A4); the agent deletes it |
| `cmd-NNNNNN.lost` | macro | a `.run` a stopped loop left behind (it may or may not have run), marked when the next loop starts |
| `ans-NNNNNN.tmp` → `ans-NNNNNN.txt` | macro | the answer, renamed when complete (neither name is ever there before: the agent never reuses a number whose files remain); read and deleted by the agent |
| `heartbeat.txt` | macro | written in place every 2 s (`Open … For Output` empties it), its last line `END`, never deleted: protocol, kind (probe/installed), a counter, ChemStation's time, the processor running the loop (`CpName$(0)`), `_InstName$`, the probe's deadline, the processors started, the last mode used, the version, `_Offline`, and `Time() - FileStat(TIME, <the heartbeat it last wrote>)` measured by the macro itself (so the gap never depends on how B.04.03's `Val$` formats `Time()`), then what it does that an older macro may not: `skip` (the review of 25a9af7) |
| `stop.txt` → `stop.done` | agent, then macro | ends the loop at its next pass; the macro renames it `stop.done`, which the agent deletes |
| `stop-pc.txt`, `stop-close.txt` (→ `.done`) | macro, in CP | written by `GCHubStop` typed at the PC and by the CloseApp hook (file #94, trap variable `GCHubPcE`), so a stop never depends on the shared flag alone |
| `cmd-NNNNNN.lost` + `cmd-NNNNNN.why` | macro | a claim set aside unrun because its answer's name was taken (another writer); the `.why` says so; the agent's wait ends with those words |
| `agent.lock` | agent, phase-0 tool | an exclusive lock held for each round trip, so two writers on the PC never interleave |
| `stopped.txt` | macro | why the loop ended (the stop file, the time limit, `GCHubStop`, ChemStation closing, a file number it couldn't use), written in place after the last heartbeat, so it is the newer of the two |

**A command file:**
```
GCHUB-CMD 1 000042 0123456789abcdef DIRECT 0003
0001 Q ACQSTATUS$
0002 Q TabHdrVal(_SEQUENCE[1], "SeqTable1", "NumberOfRows")
0003 C RunSequence
END 0123456789abcdef
```
The header is fixed-width (47 characters): protocol 1, the file's number, a fresh nonce, the mode (`DIRECT` or `CPMAIN`) and the line count (the macro takes at most 500; the agent writes at most 100, below). Each line is a 4-digit tag, `P CPIDLE` (is ChemStation's own processor idle?), `Q` (a value to read back) or `C` (a command), and the text `cmdbuild` built, unchanged. The `END` line carries the nonce, so a cut-off file is seen.

**An answer file:** a header (`GCHUB-ANS`, protocol, number, nonce, mode), then per line `L<tag>` with the value (one string: `"L" + tag + Chr$(9) + <value>`, the value exactly as read; a number with every digit of its whole part and up to six decimals, `GCHubDec$`; GC-2's B0) and `S<tag>` with `OK`, `ERR` + ChemStation's error number and message, `BUSY` (ChemStation's own processor didn't run a no-op within 3 s: a `P` line's answer, or a CP-mode command **not sent at all**), `WITHDRAWN` (CP mode: CP hadn't started the command after 30 s, so the macro withdrew it: it never runs) or `RUNNING` (CP mode: CP started it in time and it was still running after 30 s: it goes on). A file the macro refuses gets one `R` line (the tag and why) and nothing in it runs. Then `END <nonce>`.

**The macro's own checks (`gchub.mac`), before anything runs.**
- **Two passes.** The macro reads the whole file first and checks every line; one bad line refuses the whole file and nothing in it runs. Then it reads it again and runs it, checking each line again right before it runs.
- **Never** a `;`, `:` or `!` anywhere in a line. `;` separates statements in an evaluated string (GC-2's `CORE_ae.mac` evaluates `"…;" + "…"`, and `_abort$` is `"OfflineDA_Abort;"+_abort$`), `:` ends a label and `!` starts a comment.
- **Commands** (`C`): exactly `RunSequence`, `PauseSequence`, `ResumeSequence`, `StopMethod`, `DelTabRow _SEQUENCE[1], "SeqTable1", -1`, `InsTabRow _SEQUENCE[1], "SeqTable1"`, or `SetTabVal`/`SetTabText _SEQUENCE[1], "SeqTable1", ` followed only by digits, spaces, `,`, `-`, `.` and quoted text. A subset of `cmdbuild`'s allowlist: no `CmdLine` (no box), no `LoadMethod` (unused), no `Open`/`Print`/`Close` (the macro handles its own files). Nothing saves a sequence or a method, and nothing writes a file outside the mailbox.
- **Readbacks** (`Q`): exactly one of `cmdbuild`'s variables (`ACQSTATUS$`, `_SequenceOn`, …, `StartSequenceAllowed()`), `GCHubEq(1, 1)`, `GCHubEq(1, 2)` or `1`, or `TabHdrVal(_SEQUENCE[1], `, `TabVal(`, `TabText$(`, `TabColName$(`, `TabColType(` or `GCHubEq(TabVal(` on `_SEQUENCE[1], "SeqTable1", ` followed only by digits, spaces, `,`, `-`, `.`, `)` and quoted text. No `=`: ChemStation compares only in `If` and `While` conditions (help: If.htm, While.htm), so a comparison is read through the macro's `GCHubEq(a, b)` (1 or 0).
- **No names outside quotes** after the fixed start. So no line can call a macro, read a variable or start a second statement: quoted text is data. Inside quotes only letters, digits, space and `_ . , / ( ) # + % & -` (the hub's names and a kept table's values; `cmdbuild`'s rules already keep them so), and a data-file name (a `SetTabText` on `DataFile`/`DataFilename`) never holds `/`, `\` or `..` (the second guard: `cmdbuild` refuses them first).
- **The checks fail closed** (review B2). Before every call of the line or header check the verdict is set to a refusal, and a check that stops on an error (the trap saw one) refuses; the check helpers carry no trap of their own, so their error reaches that caller (help: On_Error.htm). A B.04.03 difference in any construct the checks use therefore refuses lines, never lets one through. Phase 0's `--probe-refusal` proves the check on GC-2 with raw forbidden lines.
- The agent checks the same rules before it writes a line (`macrolink.carried`), and phase 0 refuses to keep a lab's table holding a value the macro would refuse (a text with `:`), so a put-back is never refused half-way. **That holds for refusals only:** a put-back cut off half-way (the macro stopped, ChemStation closed, the connection dropped) still leaves half a table, and the fallback is to load the lab's sequence again in ChemStation (GC-2: `DEF_GC1.S`, which nothing here ever saves over).

**How a line runs.**
- `Q`: a text read (a `$` in it) is `Evaluate "GCHubA$ = " + <expr>`, any other `Evaluate "GCHubA = " + <expr>`, in GCHUB; then one string is printed, `Print #93, "L" + tg$ + Chr$(9) + GCHubA$` or `+ GCHubDec$(GCHubA)`. `GCHubNum$` (two parts of up to five digits, each through `Val$`) is exact below 10^10, so a number read of 10^10 or more (either sign) answers `ERR` "number too large to read exactly", never wrong digits (the re-review of af938e3: 123456789012 had read back `1.23457e+00689012` with `OK`). Never `Print`'s comma-separated items (they print with a space between them, and a number with six significant digits). Reads always run in GCHUB: every processor shares ChemStation's registers.
- After a line the macro refuses (`R`, `REFUSED`) or that errors (`ERR`), the message line gets one plain line, "GC Hub - ChemStation refused a remote command - the hub has the details", over ChemStation's red `GCHUB: ...`; a file that runs clean prints nothing.
- `C` in **DIRECT** mode: `Evaluate <line>` in GCHUB.
- `C` in **CP** mode: the line goes to ChemStation's own processor, as if typed on the command line, only once CP has run a no-op within 3 s (it is idle: no dialog, nothing running in it); otherwise it is not sent at all (`BUSY`). Then `CpRequest "CP", "GCHubCpRun"` evaluates it under CP's own error trap while GCHUB waits, at most 30 s. A line CP hasn't started by then is withdrawn (a go-flag GCHUB clears; `GCHubCpRun` checks it first), so a late `GCHubCpRun` runs nothing (`WITHDRAWN`); one CP started in time is still running (`RUNNING`), never reported as not run.
- Every line runs under `On Error GCHubE = _Error`, the trap GC-2's own macros use (`on error MethParmsError = _Error`). The answer carries `_Error` and `_ErrMsg$`, and the next line still runs, except that after a `C` or `P` line that isn't `OK` (ERR, BUSY, WITHDRAWN, RUNNING, a pass-2 refusal) every later `C` line in the same file is answered `SKIPPED` and never runs (reads after it still run). GC-2 on 6d0b69f (finding 5): MacroLink's `send_many` puts up to 20 commands in one file, but only for a macro whose heartbeat says `skip`; an older one (6d0b69f's runs every line of a file, and ChemStation keeps it loaded until it restarts) gets one command a file. A later file that fails as a whole says how many commands ran in earlier files. After a failed Rename of its answer (another program holding it) the macro tries again, up to 5 times 0.2 s apart, before it stops; the agent reads a half-written answer with sharing (Windows: `FILE_SHARE_READ|WRITE|DELETE`), so its read never blocks that Rename.
- `P CPIDLE`: the same no-op round trip to CP, answered `OK` or `BUSY`. It is MacroLink's `find().enabled`, so `seqtable.check_ready`'s "no dialog open" guard works on the macro too (review A1). While GCHUB waits for CP, it keeps writing the heartbeat, so a wait never reads as a stopped macro.
- Which mode is right is phase 0's to find out. The agent passes it in every command file, and the answer and the heartbeat say which one ran.

**Files the macro opens.**
- Only `#91` (heartbeat and stopped), `#92` (the command file, read) and `#93` (the answer). GC-2's macros use #3–#10, #20, #33 and #42; v9.4 used #71–#79.
- Before each `Open` the macro checks with `FileStat` that the file is as expected: an answer's `.tmp` isn't there, the heartbeat's and stopped.txt's names aren't folders, a command file is.
- An `Open` that fails (the number in use) is caught by the trap. Nothing is then printed or closed with that number, and the loop stops, saying why.
- Every `Close` names its number. A bare `Close` closes every file in ChemStation and is never written.
- **No `Delete` while it runs** (phase 0 on GC-2, 2026-12-05: ChemStation echoes every `Delete` on its message line, even with `DONTASK`; the loop's delete of the old heartbeat took the line over every 2 s). It renames instead (silent) and writes the heartbeat and stopped.txt in place; the agent deletes what was renamed for it. The one `Delete` left is in `GCHubStart`, for a rare leftover (a `stop.txt` it can't rename because `stop.done` is still there), right after `FileStat(MODE, <the same path>) = 1` (`Delete` removes a folder with everything in it, help: Delete.htm), and its start line follows the echo. After its start line the loop prints nothing until it stops.

**Ending.**
- `stop.txt`, the probe's time limit (`--stage --minutes N`, default 60; each command file renews it), `GCHubStop` typed at the PC, or ChemStation closing all end the loop at its next pass. A `CloseApp` hook sets the flag, waits 3 s and tries `CpTerminate "GCHUB"` under a trap, as Agilent's `OfflineDA_CloseOffline` does.
- The loop writes `stopped.txt` (after the last heartbeat, which stays: `GCHubStart` and the agent treat a heartbeat that a newer `stopped.txt` explains as stopped) and returns. The help says a busy processor can't be terminated, and GCHUB is busy until the loop returns, so the loop never terminates its own processor. GCHUB then sits idle, and `GCHubStart` reuses it.
- When the loop starts, before its first heartbeat, it sets aside every command file already in the mailbox (`.gone`) and marks a leftover `.run` (`.lost`): a command written for a loop that is gone never runs at the next start, however old (review A4). One it can't set aside stops the loop. The loop polls every 2 s, and every 0.2 s for 10 s after a command file, so a table write's commands follow each other quickly.

**MacroLink (`macrolink.py`), the agent's transport.**
- The same surface as `cmdline.CmdLine`: `send(cmd)`, `ask(exprs, tolerant)`, `same_window()` (a harmless context), `find()` (the heartbeat's `_InstName$`; `enabled` is whether ChemStation's own processor ran a no-op within 3 s, review A1) and `status()` → `("ok", None)` or `("not-running", why)`. So `seqtable`, `phase0` and `seqrunner` run on it unchanged. It raises `cmdline`'s exceptions (since stage 2, `cmderrors`'), with these meanings:
  - `Unavailable` (nothing ran): the macro isn't running (or runs offline), it didn't claim the file within 10 s (taken back), or a restarted loop set the file aside.
  - `Refused` (nothing ran): consent off, a line it won't carry, or the macro refused the file.
  - `NotTaken` (unknown, the log decides): claimed but no answer in time, or `RUNNING`. `Busy` (nothing ran): CP didn't run the no-op (a CP-mode command wasn't sent), or `WITHDRAWN`.
  - `CmdError`: ChemStation's own error.
  - `AnswerMissing`: a value it couldn't read.
- **Liveness** is the heartbeat's age (under 15 s, from the file's time on the same PC), checked before every command file. A heartbeat read without its `END` line (caught mid-write) is read again after 200 ms; still half written, the macro is judged not running and the words say so. **Consent** (`consent_fn`) is asked before every command file, reads too.
- **The refusal words name the real cause, checked in this order.** First the macro: "the GC Hub macro isn't running in ChemStation (no heartbeat for 47 s: …)" or "(it stopped: the stop file)". Only then consent: "Allow remote control is off at this PC (tray)". The first is never said when the second is true.
- One command file at a time (a lock). Any exception while waiting (a timeout, an error, Ctrl+C) takes an unclaimed file back, and `in_flight` says whether it did; an agent that starts takes back unclaimed files older than 30 s. A readback goes in files of at most 100 lines: a full one costs the macro about 15,500 statements (its two passes; 155 a line), and the wait grows by 0.25 s a line on 45 s. A readback is capped at 2 minutes, like v9.4.

**The installer (`macroinstall.py`).** Ryan: "make an installer that does the detecting and installing itself, no one is going to find out where chem32 is and all that. make it easy".
- **Finding ChemStation**, in this order:
  1. `ChemStation.ini` in the Windows folder: `[PCS] Path`/`REV`/`Instruments`, and `[PCS,n]` `InstName`, `_AUTOPATH$` (the folder ChemStation loads `user.mac` from) or else `Program=`'s folder.
  2. `win.ini`'s `[PCS,n]`, as the agent's `corelog` already reads.
  3. The running ChemMain.exe's image path (a query-only handle: `QueryFullProcessImageNameW`, nothing sent).
  4. `C:\Chem32\CORE` if it exists.
- It reports the instruments and their `InstName`, ChemStation's `REV`, the CORE folder, and whether `user.mac` exists and what it holds.
- It **refuses and explains**, never guesses, when: no ChemStation is found; two installs (two different CORE folders) are found; `user.mac` isn't plain text; or the CORE folder isn't writable (it then says plainly that it needs an administrator: one runs the install, or gives this user write access).
- **`install()`**:
  1. Back up `user.mac` to `user.mac.gchub-<time>.bak` beside it (never over an earlier backup).
  2. Add the GC Hub block once, after the existing lines, between `! --- GC Hub (do not edit) ---` and `! --- end GC Hub ---`. Every existing byte stays as it was, encoding and line endings included. GC-2's `Macro "AsapAIA.mac"` line (the CDF export) is production-critical and stays first.
  3. Copy `gchub.mac` (a versioned header and the mailbox path) into CORE.
  4. Read both back to check them.
  5. Say what it did in plain words.
  Installing twice changes nothing. `dry_run()` says exactly what install would change. `uninstall()` removes only the marked block (after a backup) and its own `gchub.mac`.
- **The block can't break ChemStation's start-up** (review B1). `CORE_top.mac` runs `macro "user.mac"` with no error trap, and the views and menus load after it. So the block is `On Error Print "GC Hub macro not started - " + _ErrMsg$`, then `If FileStat(MODE, _AUTOPATH$ + "gchub.mac") = 1 Then` `Macro "gchub.mac", go` (loads the file from `_AUTOPATH$` and runs its last macro, `GCHubStart`) `Else` a one-line print `EndIf`, then `On Error`. It takes effect at ChemStation's next start. Phase 0 proves the exact block (the kit's start file, pointed at the probe copy) with the macro file there and not there.
- It is written to be called from the tray and the hub later. This round it is used only through the phase-0 CLI, behind its own flag, `--yes-install-into-chemstation`.

**Phase 0 for the macro (GC-2, a person at the PC, ChemStation idle).** `python -m gc_agent.chemstation.macroprobe`:
- `--locate`: what was found, and the install's dry run. Changes nothing.
- `--stage [--minutes 60] [--absent | --broken]`, only while no loop may be alive (above) and the log shows ChemStation idle: the probe copy of `gchub.mac` (kind "probe", the time limit) and the start file (`gchub-start.mac`: user.mac's block, line for line, pointed at the probe) go beside the mailbox, not into CORE, and `user.mac` is untouched. The line to paste, `Macro "<path>\gchub-start.mac"` (no `go`: loaded as ChemStation loads user.mac), is put on the clipboard. `--absent` renames the probe away first, so the block's other branch is proven too; `--broken` writes a deliberately broken probe (an `If` with no `EndIf`), so the block's `On Error` is proven on GC-2 (optional).
- `--status`: the heartbeat's age, counter, processor and mode, and ChemStation's own gap between `Time()` and the heartbeat file's time (measured by the macro; `GCHubStart` compares the two). `--ping`: three round trips (an empty file, `GCHubEq(1, 1)`, and a read that must fail) with their times. `--read-shapes` (idle GC only, read only): every read shape the product uses, each in a command file of its own, pass or fail with the value or ChemStation's words: a number literal, `GCHubEq(1, 1)` and `(1, 2)`, every `READ_VARIABLES` entry, `TabHdrVal` rows and columns of SeqTable1, `TabColName$(…, 1)`, `TabColType` of `SampleName`, and `TabVal`/`TabText$` of row 1 (row 0 when the table is empty) with a kept-number `GCHubEq` of row 1's `Vial`; run under `--encoding ansi` too. `--ready`: each guard that stops a start (CP's no-op, `StartSequenceAllowed()`, `_SequenceOn`, `ACQSTATUS$`).
- `--read-table`: `phase0.read_table` over MacroLink, and how long it took.
- With `--i-am-at-the-pc`: `--probe-refusal` (raw forbidden lines, each in a file of its own: a verb, a name outside quotes, `;`, a line over 207 characters, a label; each must come back refused), `--write-test-table`, `--run-test`, `--stop-test` (refused unless the log shows a sequence on AND ChemStation's table is the test table: never a lab sequence, review A3), `--restore-table`, `--stop-macro`. The test-table steps need `--qc-name` (no default). `--mode direct|cp` picks the execution mode. `--install`/`--uninstall` need `--yes-install-into-chemstation`.
- `--run-test` first asks for the QC sample's name to be typed on the console (anything else, or no answer: "Not started ... Nothing was sent"; GC-2 on 6d0b69f, A11b: the block pasted twice would have started a second real run). It follows ChemStation's log until the sequence is off (`--no-follow`: it returns once the sequence is on): only injections after the log as it was before RunSequence, each run's data file said when its own line appears (the first the log names at or after its injection: GC-2 logs it after), and an end line that tells the test table's natural end (exit 0) from a stop (Stop or Abort at ChemStation, or StopMethod), an abort by an instrument error, or an early end (exit 1). Every 5 minutes it notes the heartbeat's age and times an empty round trip. That shows whether the loop keeps answering during a run, and it renews the probe's time limit, which a 40-minute test run would otherwise outlast.
- Every op says what it did and what it sent. Each op's output is also added to `gchub-phase0-record.txt` beside the mailbox.

**What phase 0 must answer, and how the kit records it:**

| Unknown | Where it shows |
|---|---|
| `Macro "<path>", go` loads `gchub.mac` on B.04.03 (its syntax accepted) and `GCHubStart` runs | the message line after the paste (the person copies it); `--status` sees a heartbeat |
| `CpStart`/`CpRequest` run the loop in its own processor, ChemStation stays usable (menus, a method load, the command line) and shows no "busy" | `--status` shows the processor `GCHUB`; the person checks the menus (handoff step 5) |
| `Open`/`Input Using "L"`/`Print #`/`Close #`, `FileStat`, `FindFile$`, `Rename`, `Delete` work in the agent's folder; #91–#93 are free | the heartbeat appears and `--ping` round-trips; otherwise `stopped.txt` names the file number |
| a readback through `Evaluate "Print #93, …"` gives v9.4's values | `--read-table`'s rows against ChemStation's table on screen |
| the error trap catches an evaluated line's error and carries `_ErrMsg$` | `--ping`'s third round trip answers `ERR` with ChemStation's words |
| table commands run from GCHUB (DIRECT) as when typed | `--write-test-table` reads back as written; else repeat with `--mode cp` |
| `RunSequence` from GCHUB returns at once (the loop keeps beating) and the run is normal | `--run-test`'s round-trip time; `--status` during the run (the heartbeat's age); the person watches the run |
| `StopMethod` from GCHUB stops the blank, and vial 2 never runs | `--run-test --no-follow` then `--stop-test` during the blank |
| an acquisition is normal while the loop runs | handoff step 6: a blank run started at the PC |
| the loop ends cleanly on `stop.txt`, and ChemStation is fine after | `--stop-macro` reads `stopped.txt`; the person checks ChemStation |
| which mode worked | every op prints the mode, and the answer files and heartbeat carry it |
| the user.mac block works in direct execution (`On Error` and `If`/`Else`/`EndIf` outside a macro, `FileStat`, `Macro …, go` inside `If`) and says only its one line | the paste of `gchub-start.mac` with the probe there and with it renamed away (`--stage --absent`), and optionally a broken probe (`--stage --broken`): the message line must show only the expected line |
| `_AUTOPATH$` ends in a backslash, as `_AUTOPATH$ + "gchub.mac"` needs | the person types `Print _AUTOPATH$ + "gchub.mac"` (expected `C:\Chem32\CORE\gchub.mac`) |
| the macro's check refuses on B.04.03, not just in the interpreter | `--probe-refusal`: every probe refused, nothing on the message line |
| CP's no-op answers at once when idle, and doesn't with a dialog open; `StartSequenceAllowed()` is 0 with the Sequence Table window open | `--ready` idle, then with a method dialog open, then with the Sequence Table window open: it must name the guard that fired. If neither fires for the Sequence Table window, `StartSequenceAllowed()` alone is not a guard against a person's open window, and the handoff's "close every window with Cancel" is the only one |
| how fast ChemStation runs the macro (a 100-line readback file is about 15,500 statements) | `--read-table`'s duration, and whether ChemStation stayed responsive |
| ChemStation's `Time()` and the file system agree (GCHubStart's "already running" test) | `--status`'s gap, measured by the macro |

**Before the installer ships (required, not optional):** ChemStation closed the normal way with the loop running (the `CloseApp` hook ends it; ChemStation must close without an error or a hang), and one supervised start through `user.mac` (the installed block, with a person at the PC; the heartbeat and `--status`, "kind installed", are the proof, never the message line: see Part B below).

**After phase 0 (not this round).**
- **Log bridge.** The block's `cmdline`/`cmdline_detail` become `macro` ("ok"/"not-running") and `macro_detail`, from `MacroLink.status()`. `cmd_consent` becomes the tray alone; liveness is reported separately, so a stopped macro never reads as "remote control is off". The table runner and phase 0 take a MacroLink in the mode phase 0 proved.
- **Hub.** Setup part 3 shows "GC Hub macro installed and running" (the heartbeat) instead of "command line found". The four steps are the macro's.
- **Tray.** "Install the GC Hub macro" (`macroinstall.install`, then "restart ChemStation to start it"), "Uninstall", and the macro's state.
- **Speed.** `seqtable.write` may send a block's commands as one command file (one round trip); the macro already takes several lines a file.

**Build notes (this round).**
- *Tests run the real macro.* `tests/fakes/macro_interp.py` interprets the part of ChemStation's macro language `gchub.mac` uses. Command processors are generators on the test's clock: `Sleep` yields. It runs over v9.4's fake ChemStation (`fake_cmdline`: its table, sequence and log). Where the help is silent it takes the stricter reading:
  - `Input Using "L"` keeps a line's carriage return;
  - an `Open` of a number in use is an error;
  - a bare `Close`, or a path outside the test's folders, fails the test;
  - `Evaluate` splits on `;`.
  The loop, MacroLink, phase 0's four steps (DIRECT and CP) and the CLI are all tested end to end on it. `test_cs_macro_static.py` holds the macro's text to the rules above.
- *Phase 0's new guard.* The macro never runs a `:`, but v9.4's put-back allowed one in a kept text. `phase0` now asks a transport that has `carries()` before keeping the lab's table and before a put-back sends its first `DelTabRow`, so the macro can never leave a table half put back. The command line has no `carries()`, so v9.4's behaviour is unchanged. GC-2's `DEF_GC1.S` holds no `:`.
- *Found in the build.* Two things the first draft got wrong, both fixed:
  - In CP mode, the loop stopped beating while it waited for CP, which would have read as a stopped macro.
  - The probe's first 30-minute limit expired during a 40-minute test run, so step 4's `StopMethod` would have found no macro.
- *Re-review.* `--stage` also refused only while the status was "ok", so a loop stuck in a command (no heartbeat, never stopped) was staged again: now it refuses while a loop may be alive (above). Also: tests for the last two mutants (the loop's own `_Offline` check; a stale file the sweep can't set aside stops the loop), the time gap measured by the macro, the data-file guard, `RUNNING` apart from `WITHDRAWN`, the plain administrator wording, and `--stage --broken`.
- *Review fixes (the blind review).* Every finding is fixed, with tests: A1 (CP's no-op as the dialog check; the handoff's close-every-window, OK-the-dialog, no-Ctrl+C and frozen-command-line words), A2 (`--stage` refuses while the macro runs), A3 (`--stop-test`), A4 (stale files set aside at loop start, taken back on any exception and as orphans), B1 (the guarded block), B2 (the checks fail closed; `--probe-refusal`), B3 (no offline session), and the cheap ones (Delete only a file, the install flag, the time gap, the read's duration, CP's no-op before a command and the withdrawal, `--qc-name` required). The review's probes are real tests (`test_cs_macro_review.py`), its mutant runner is `tests/agent/macro_mutants.py` (opt-in), and every mutant is killed by the behaviour or the static tests; the four that survived first (the inside-quote set, the layout, the nonce, the 500-line cap) have tests of their own.

**Stage 2: the switch-over (built 2026-12-05, on `feat/v9.5-macro-bridge`; nothing released until phase 0 passes).** Ryan's brief: switch the product over to the macro, keep every choice phase 0 decides as a setting with the safe default, make the installer easy, and say plainly why remote control is locked.
- *The agent.* The log bridge builds a `MacroLink` on the agent's mailbox and hands it to `SeqRunner` and `Phase0`; v9.4's command-line route is gone (`cmdline.py`, `cmdwin.py` and their tests git rm'd; the exceptions moved to `cmderrors.py`; nothing in the agent sends a window message to ChemStation: a test greps for it). The heartbeat block carries `macro` (`macrostate`: ok, not-installed, installed-not-running, stopped, offline, stale, closed), `macro_detail` and `macro_version` in place of `cmdline`. The real cause first: ChemStation closed beats a stale heartbeat; a `stopped.txt` beats "installed"; a ChemStation start after that stop means the macro didn't start with it. **This departs from "After phase 0" above:** `cmd_consent` is the tray's Allow remote control AND the macro ok (not the tray alone), and every refusal names whichever is the real cause (`LogBridge.consent_why`: the macro first, then the tray), so a stopped macro still never reads as "remote control is off". The tray's Allow remote control is available whenever the log bridge runs, so a person can allow an install from the hub before the macro runs.
- *Phase 0's choices, as settings (safe defaults, not guesses).* `cs_settings.macro_mode` "cp" (a command runs in CP only after CP's no-op, withdrawn after 30 s; the alternative "direct" runs it in GCHUB) and `macro_cp_guard` true (the no-op as the "no dialog" readiness guard). Both go to the agent in `cs_config`; the agent's own defaults are the same. Setup part 3 shows them ("Phase 0 settings (the safe choices)"). `StartSequenceAllowed()`, `_SequenceOn` and `ACQSTATUS$` are checked whatever they say.
- *Pause and stop rechecks* count from when the send returned, not from the pass's start: the macro may wait up to 30 s for CP, and v9.4's box answered in seconds (found when the not-taken tests moved onto the macro: a PauseSequence still running in CP was sent twice).
- *The installer, made easy.* Both paths call `macroinstall.install()` after its dry run, whose words are shown. Tray: "Install the GC Hub macro into ChemStation…" (a confirm dialog naming what changes, then the result), "Remove the GC Hub macro", a status line "ChemStation macro: running / installed, restart ChemStation once / not installed …", and "Why is remote control locked?" (the hub's Help entry for the state). Hub: control requests `macro-check` (the dry run) and `install-macro`, an op only (`macrosetup`; `run_setup.macro_request`, `POST /api/admin/instruments/<id>/run-setup/macro {action}`), refused by the hub and the agent unless Allow remote control is on at the PC (someone is there), one at a time; Setup part 3's macro block shows the state, "Check GC-x first", "Install on GC-x" (after a check; the dialog waits for "someone is at GC-x"), the agent's words, and "Restart ChemStation once on GC-x" after an install.
- *The hub's lock.* `cs_status` keeps the macro keys only when sent (as `table_note`) and still takes v9.4's `cmdline` keys, which unlock nothing. `run_setup_rules.control_lock(f)` → `{reason, text, help}`: not-reporting (no block, or stale: "its agent may be updating"), agent-old (a log block without `macro`), log-off, the macro's own state (not-installed, not-restarted, closed, offline, stopped incl. stale, with the agent's detail), then remote-control (the tray). `control_ok` needs `macro_running` AND the four steps, recorded afresh over the macro (checklist items 95-98; v9.4's 91-94 proved the command line and don't count; a rollback still reads them); `sequences._in_table` keeps a v9.5 agent's leased runs put while its macro doesn't answer for a moment. Part 3's lock line ("Remote control is locked: …") links `/help#lock-<reason>`; the fold opens by itself on the locks the page can fix.
- *Help.* "Why is remote control locked?" (`/help#remote-control`) in the existing Help page, one entry per reason incl. "Why not DDE?"; `tests/test_help_lock_entries.py` holds every hub and tray link to an entry.
- *Tests.* `tests/fakes/macro_pc.MacroPC` (the real macro over the fake ChemStation; `dialog()`, `freeze()`, `stop()`, `closed()` stand in for the window states v9.4's tests used) carries every v9.4 logic test that drove the box; `test_v95_e2e_table.py` runs a block end to end through the hub's routes over the macro; `test_ui_v95_setup_macro.py` drives part 3 and Help in Chrome.

**Phase 0 finding, fixed before PART B (GC-2, 2026-12-05, step A4, on 92d582e).** After the start line was pasted, ChemStation's message line said "Deleted C:\Users\user\AppData\Local\ASAPLabs\gc-agent\cs-mailbox\heartbeat.txt" and stayed on it; "GC Hub macro started (probe)…" never showed; no dialog, ChemStation stayed Ready. A3 and A3b (the guarded start block with the macro absent and broken) worked as designed, so the block is proven on B.04.03. Every beat's `Delete hb$, DONTASK` had printed over the start line. Fixed as above (no `Delete` while it runs; the files table). The interpreter fake now echoes every `Delete` on the message line as ChemStation does, `test_cs_macro_message_line.py` holds the line to the start line after many beats, commands and a stop, and the static test allows `Delete` only in `GCHubStart`.

**Phase 0 on GC-2, part 2 (92d582e, 2026-12-05 ~20:30), fixed before PART B.** ChemStation stayed Ready for the hour, no dialog or crash, the loop in its own processor (the processor list ends in GCHUB); `Print _AUTOPATH$ + "gchub.mac"` gives `C:\Chem32\CORE\gchub.mac`. Found:
- **ChemStation B.04.03 SP1 writes the mailbox files in UTF-16 LE with a BOM, and names the files it creates (Open, Rename) in capitals** (`HEARTBEAT.TXT`, `STOPPED.TXT`). The agent read cp1252 by lower-case names, so `--status`, `--ping` and `--probe-refusal` said "isn't protocol 1", and after the self-stop "never started". MacroLink now decodes every mailbox file by what it is (`macrolink.decode`: BOM UTF-16 LE/BE, UTF-8, BOM-less UTF-16 by its NULs, else cp1252) and matches every name in any case. Whether ChemStation's `Input #` reads ANSI isn't known, so command files are UTF-16 LE with a BOM, as ChemStation writes its own, until phase 0 says otherwise: `macro_cmd_encoding` (`utf-16-le` | `ansi`), a hub setting in `cs_config`, and macroprobe `--encoding`. The macro also finds its command files when `FindFile$` lists names in capitals.
- **`Val$(Time())` printed `1.79653e+009`** (six significant digits, about ±10,000 s). Every time the macro writes is now whole (`GCHubNum$`: two `FLOOR`'d parts of up to five digits each; `FLOOR` is in the help).
- **Typing `GCHubStop` didn't stop the loop**, although the help (CpStart.htm) says all command processors share global variables, so the flag should have been seen. The cause isn't known; the message line was being overwritten every 2 s, so an error may have been hidden. `GCHubStop` and the CloseApp hook now also write a stop file (`stop-pc.txt`, `stop-close.txt`) that the loop checks every pass, under their own trap variable and file #94, and `GCHubStop` prints "GC Hub macro stopping - ...".
- The fake ChemStation now behaves as GC-2's (UTF-16 LE `Print #` with a BOM, capital names, case-blind file functions, `Input #` reading UTF-16 and ANSI only when a test says so, `Val$` at six digits, `FLOOR`). The regression tests read GC-2's heartbeat and an upper-case `STOPPED.TXT` byte for byte; the agent's tests also pass on a case-sensitive volume (Ubuntu CI is one).

**The stage-2 review at 2842da2: commands safe, the install not. Fixed:**
1. The hub sends `install` only after this GC's last macro request was a check that came back done and installable within 15 minutes.
2. A hub-sent install shows a Yes/No box on the GC PC's screen with the dry run's words ("GC Hub wants to change ChemStation on this PC: ..."), on its own thread so the bridge goes on; only Yes installs; No, no answer in 5 minutes (`MessageBoxTimeoutW`) or no desktop session (`OpenInputDesktop` fails, e.g. locked) changes nothing and says so. Allow remote control is no proof that someone is there (it stays on, and carries over from v9.4).
3. Installing is off until an admin turns on "Allow installing the GC Hub macro on GC-x" (`macro_install_allowed`, default off, in `cs_config`): the hub refuses `install`, the agent refuses `install-macro`, the tray hides Install and Remove. A check is allowed either way.
4. The macro stops only after 5 failed heartbeat Opens in a row (one sharing clash doesn't end it); MacroLink reads a heartbeat that fails with an OS error again and never takes it for none (so an old `stopped.txt` can't make a running macro read as stopped), and "half written" is said as such, never "no heartbeat for 0 s".
5. An answer-name clash sets the claim aside (`.lost` + `.why`) and the loop carries on; `agent.lock` keeps the agent and macroprobe from writing at once.
6. In DIRECT mode with the dialog check on, a CP no-op goes before each command file. Each step keeps the phase-0 settings it was done with (`done_settings`); one done with other values than the GC's settings now no longer counts ("done with other phase 0 settings: run it again").
7. Help no longer says the tray's install needs Allow remote control; every restart prompt says "when no run is going"; macroprobe's `--mode` defaults to `cp`; DEPLOY.md and the release notes say never to roll back with a hub sequence running on a macro GC, and that a v9.4 hub's "needs agent v9.4 or later" is misleading then.

**The re-review (02310ba..b190ba0; ready for GC-2's B0).** Fixed: `macroinstall.install()`/`uninstall()` read `user.mac` and `gchub.mac` again right before writing and refuse if they differ from what the check saw (an edit made while the hub's Yes/No box or the tray's dialog was up was lost); an OS error around `agent.lock` or the command file is `Unavailable`, never a bare OSError the logic doesn't catch, and the macro's state is checked first; the bridge's state read clears what the macro renamed while idle (`clear_renamed`: a fresh `.gone` waits a minute for a sender in another process), so `stop-close.done` never makes the next start's one `Delete` flash; macroprobe `--stop-macro` refuses while a sequence is on; the tray's Remove shows whenever the macro is installed; the install switch is in the GC's event history and Activity feed; tests never give MacroLink the fake clock with the real sleep (a static check). Open, for phase 0: CP mode and the dialog check rely on `GCHubCpGo`/`GCHubCpDone`/`GCHubCpPong`/`GCHubCpLine$` being shared between CP and GCHUB, which the help says (CpStart.htm) but GCHubStop's failure leaves unproven; the handoff's A8(a) stops before A11 if CP doesn't answer with nothing open.

**Phase 0 on GC-2, B0 (fcf3745, 2026-12-06): stopped at step 6.** ChemStation stayed online and Ready, no dialog; nothing installed. The UTF-16/capitals fix works (`--status` read the night's `STOPPED.TXT`), the start line showed "GC Hub macro started (probe) - mailbox …" and stayed, `_AUTOPATH$` is `C:\Chem32\CORE\`, `--status` saw the loop in GCHUB with `Time()` and the heartbeat's time 0 s apart. Found and fixed:
- **Every readback failed**: `Print #93, "L0001", Chr$(9), (1 = 1)` is "Syntax Error in cmd/fct Evaluate." in every mode and encoding (the line reached ChemStation intact; the red `GCHUB: …` stayed on the message line). ChemStation compares only in `If`/`While` conditions. Readbacks are now `GCHubEq(1, 1)`, `GCHubEq(1, 2)` and `GCHubEq(TabVal(…), <number>)` (`cmdbuild.compare_probe`/`same_number`, `macrolink.Q_EXACT`/`Q_STARTS`, the macro's `GCHubQWhy$`, cmdbuild's grammar), each answer line one string, a number through `GCHubDec$`, and MacroLink keeps a value exactly as read (a text's spaces too). `--read-shapes` checks every shape on GC-2 before A5.
- **`GCHubStop` typed did nothing visible** (a blank message line, no `stop-pc.txt`, the loop beat on to its time limit). Its first statement now prints "GC Hub macro stopping - typed at the PC"; `GCHubStopPc` does the rest, and a step that fails prints which and `_ErrMsg$`; the end says "… stop-pc.txt written, the loop ends within 2 s". The handoff's B0 step 7 types a diagnostic sequence first (`Print "GC Hub test 1"`, `Print Check(Macro, GCHubStop), Check(Variable, GCHubRun), GCHubRun`, `Print GCHubDir$`), then `GCHubStop`.
- **Help Return.htm: "If there is no calling macro, the Return does nothing."** A macro typed or pasted, run by `Macro …, go`, `CpRequest` or a hook has no calling macro, so a bare `Return` there may not end it. `GCHubCpRun`'s withdrawn-line guard was one (`If GCHubCpGo <> 1 Then Return`), as were `GCHubStart`'s refusals (offline, no mailbox, already running). Those macros now have no `Return`: `GCHubCpRun` is one `If`, `GCHubStart` (still the file's last macro) calls `GCHubStartGo`, `GCHubStop` calls `GCHubStopPc`; `GCHubEq` returns once, at its end. A static test holds every entry macro to no `Return`. A loop started some other way in an offline session (GCHubStart refuses there) touches nothing: no start sweeps (they would rename an online loop's waiting and claimed files in a shared mailbox), no `stopped.txt`; it only says "GC Hub macro not started - this is an offline ChemStation session".
- **Tests on GC-2**: two tests gave `install()` the fake PC's `C:\Users\lab\…` mailbox, which `install()` tried to create on Windows (PermissionError). Every test install now makes its mailbox in a temp folder (`conftest`), and the tray's install passes the agent's own `cs-mailbox`. The handoff uses `--basetemp %TEMP%\gchub-pt` (the fake refuses folders outside temp).
- **The fake now follows the help where it was lenient** (`tests/fakes/macro_interp.py`): a relational or AND/OR/NOT operator outside an `If`/`While` condition is a syntax error, and `Evaluate` reports it as "Syntax Error in cmd/fct Evaluate." with the processor's echo on the message line, as GC-2 showed; `Print`/`Print #` join items with one space; a number printed or put in a string prints with six significant digits (`1.79653e+009`); a bare `Return` with no calling macro does nothing; a macro that returns a value can't be called by its name alone; `Parameter` and `Local` only as a macro's first statements; a ChemStation error reading a system variable is a trappable error; `TabVal` gives the stored number (no `%.6f` text in between); `Open` of a new file keeps the name's case (fcf3745's `heartbeat.txt`), `Rename` gives capitals.

**Phase 0 on GC-2, B0 and Part A on 6d0b69f (2026-12-06/07): passed.** GCHubStop and the stop file work; all 21 read shapes pass in utf-16-le and ansi; A5–A12 passed (A10 on its rerun). Fixed after it:
1. **A10: a claimed read file went unanswered for 70 s** (someone typed in the command line and opened menus during a CPMAIN `--read-table`; the first typed line never showed; the macro recovered by itself). Four later reads with typing and a held menu didn't reproduce it, and GC-2's log keeps nothing of it, so the cause stays unknown. A claimed file not answered in time now says what is known (`NoAnswer`, a `NotTaken`): the heartbeat's age then, how far the macro got (the half-written `ans-<n>.tmp`, any encoding and case: its S-line count and last tag), then up to 60 s more for the answer ("answered N s late" or "no answer in 60 s more (heartbeat then …)"). A read (Q lines only) uses its late answer (then gives the macro up to 10 s to beat again), or, with none and a fresh heartbeat, is read once more under a new number (a number whose files remain is never reused, so two files never race on one); a command is never sent again ("it may have run; the readback or ChemStation's log decides"). The probe prints each such file. Read files never carried a `P` line: the macro asks CP only for a `P` line or a `C` line in CPMAIN, so reads never touch CP. The hub's phase-0 step guard did (its `find()` ran CP's no-op before every step, the read too); it now asks `alive()` (the heartbeat only). The per-file dialog check before DIRECT-mode commands (stage-2 review) stays: in DIRECT mode a command runs in GCHUB without asking CP, so CP's no-op is its only dialog guard there.
2. **Finding 6: the Sequence Table window open, and `--ready` said Ready** (CP ran the no-op at once). Before every table write and RunSequence, `seqtable.check_ready` also reads chemmain.exe's top-level windows (`cswindows`, read only: EnumWindows, IsWindowVisible, IsWindowEnabled, the title, class and owner, the process image name; no screen rectangles): ready only when exactly one visible chemmain.exe top-level window has "(online)" in its title (the main window), it is enabled, and no other is visible; otherwise "the Sequence Table window is open at the PC: close it first" (named from the title). A list that can't be read refuses too. GC-2's capture: nothing open, 29 windows, one visible (`WindowsForms10.Window.8.app.0.378734a`, "D7096 (online): Method and Run Control "); Sequence Table and Sample Info are visible `#32770`s that disable the main window. `macroprobe --windows` lists them (title, class, visible, enabled, owner) with the rule's verdict, and `--ready` says it.
3. **Finding 5: a 60-row put-back took 16.7 min** (about 1,300 single commands, 0.6 s each). `seqtable.put_rows` (phase 0's put-back and the hub's block writes): the rows are inserted, an inserted row is read (row 1, and the last as a cross-check: if they differ, every cell is set), only the cells that differ from it are set, up to 20 commands to a file (`send_many`; the macro's `SKIPPED`). The readback compare still decides (what a difference does since the review of 25a9af7: below). On the fake's GC-2 columns a 60-row put-back sets 179 cells (119 then, plus Method, always written since the review) in 13 files.
4. **Findings 3 and 4: the follower** printed the last injection already in the log, paired an injection with the run before's data file (GC-2 logs a run's "load Data from file" line after its injection), and called a StopMethod a natural end. Fixed as above (`--run-test`); `corelog.LogState` keeps `data_file_at`. Product paths: phase 0's hub-run test block paired the same way (its B8 `data_file_mismatch` was wrong on GC-2's order) and seqrunner's B8 warning compared the stale name: both now take the first name logged at or after the injection. seqrunner attributes runs by injection count and vial, and the outbox links a CDF by its own name, never the log.
5. **A11b: the block pasted twice** would have started a second real run: `--run-test` asks for the QC name to be typed.
6. **Finding 8: GCHubStop's first line was overwritten within the second**: the line that stays says "GC Hub macro stopping - GCHubStop was typed at the PC, the loop ends within 2 s" (a comma: the macro's own text never holds a `;`).

**Part B on GC-2 (6d0b69f, 2026-12-07): passed.** B1: ChemStation closed with the probe running, in about 2 s. B2: installed, ChemStation restarted, `--status` said "kind installed", a blank (BLANK_B2_1207.D) wrote its CDF (58,100 bytes) with the GC Hub block in `user.mac`. B3: uninstalled; `user.mac` byte-identical to the original 422 bytes, `gchub.mac` gone, ChemStation started normally. What it showed:
- **The message line is no proof of a start.** On B.04.03 start-up it goes "Loading Macros from …STARTUP.MCX", "Loading Method …SIMDISTB.M…", "Loading most recently used Menu and View…" and ends on "Welcome to GC ChemStation.", which covers the AsapAIA line and "GC Hub macro started (installed) …" alike. The heartbeat began about 20 s after launch. The proof is the heartbeat (`--status`, the tray, Setup part 3); the wording that sent people to the message line at start-up (the "didn't start with it" state, the installer's next step, DEPLOY.md, the release notes) now says so, and points to typing `GCHubStart` when it never starts. A pasted start (phase 0) still shows its line, as before: nothing overwrites it.
- **The post-run report is a pane inside the main window**: after the blank, 29 chemmain.exe top-level windows, only the main one visible and enabled, so the window rule stays as built (a test holds the post-run state ready).
- Right after start-up the processor list is shorter (CP, CP2, CP3, CpPluginServ, CPRCAdapter, CPRC, CPBatch, CPBatchDraw, GCHUB); GCGUI, AE_CP, AEQ_CP and CPNavTable come later. Nothing requires them.

**The blind review of 6d0b69f..25a9af7: not ready; fixed.**
- **A macro that doesn't skip never gets a batch.** The 6d0b69f macro is protocol 1 too and ran [OK, ERR, set row 2] through. The heartbeat now ends with a capability, `skip`; `send_many` batches only for a macro that says it (a test runs the 6d0b69f macro text). A capability rather than a new protocol: a protocol 2 agent couldn't read from a protocol 1 macro at all until ChemStation restarted.
- **A readback that differs is never written over.** InsTabRow copies row 0 (help: InsTabRow.htm), so a cell left as inserted that differs means someone or something touched the table. `seqtable.fix_left` (the block write and the put-back): `check_ready` again (windows, no sequence, idle); then only if every differing cell is one this write left, those cells are set (no DelTabRow) and compared again; otherwise `Mismatch`, so the block is refused and the put-back reports it. A cell is left only when the inserted row's text is EXACTLY the text wanted (never the readback's lenient Method compare), and Method is always written.
- **The window rule** looks only at the online main window's own process (an offline ChemStation is another one), ignores classes that can't write the table (tooltips, WinForms tooltips, ComboLBox, GDI+, IME, .NET helpers), reads the windows again a second later before refusing (a window gone by then never refuses), names an untitled window by its class, and still refuses a disabled main window. The runner never empties its table (`_clear`) under an open window: it leaves its rows, says so in the refusal, and runs nothing.
- **The readback's own budget** ending a wait is `AnswerMissing`, as before, never a late answer.
- **The probe's end line** counts this run's aborts by time (logged at or after RunSequence), never by their place in the log's tail.
- The "didn't start with it" state adds: if ChemStation doesn't know GCHubStart, the macro file didn't load: restart ChemStation once; if it still doesn't start, Remove and Install again from the tray.
- Tests for the review's surviving mutants: a BUSY `P` line, a pass-2 refusal, WITHDRAWN and RUNNING each skip the commands after them; the last-row cross-check; `every`; the second compare; a number with an answer file left is never reused; the stop and instrument-abort end lines.

**The re-review of a07ae33: the earlier findings fixed; four more, fixed.**
- **N1: a put-back is never marked done after its strict compare failed.** `fix_left` always ends with the caller's compare. When its lenient re-read finds no difference, the strict compare failed on something it can't see (a number past six decimals, such as a row 0 Multiplier of 1.0000001 that reads "1"; Method's case; a comparison ChemStation can't be trusted with), so every cell the write left is set (they are the agent's own; readiness and the row count were just checked) and the compare decides.
- **N2: the runner's clear is retried.** A clear refused (a window open at the PC, at a block's end or after a write stopped part-way under a dialog) is kept in the ledger (`cs_table_clear`) and tried again each pass with no block running, once the log shows the sequence off, no window is open, and ChemStation's table is still the hub's (that block, or its leading rows with each cell as written or still ChemStation's initial value: `seqtable.holds_part`). A table someone changed meanwhile is theirs and is left as it is. Until then a block is refused with "the hub's own unfinished rows are still in ChemStation's table", never "someone's sequence".
- **N3: the capability is the one judged under agent.lock.** `send_many`'s own heartbeat read only sizes a file; `_ready`, under the lock, refuses a file of several commands (`NoSkip`, nothing written) unless the heartbeat it judged says `skip`, and `send_many` then sends one command a file.
- **N4: a Rename that says it failed but renamed** ends no loop: the macro stops trying once the answer's name is there (`FileStat(MODE, ans$) = 1`).
- **The quick-check of b890030 (four leftovers).** A pending clear is tried only while the log shows ChemStation idle (`seqtable.idle`), at most once a minute (`CLEAR_RETRY_S`), and its "not emptying" warning is said once (it read the whole table every pass while a person set up a single run: about 48 read files a minute). A block written and read back whole is still the hub's only on an exact match (`holds`: a person's edit back to row 0's value, or a row deleted, is theirs); a write that stopped part-way keeps `holds_part`. `macroprobe --status` says "Batching: on" (the macro says `skip`: up to 20 commands a file) or "Batching: off" (one command a file), so a timing run can't fall back unseen. The reviewer's B4 (the check under agent.lock decides) and B8 (a person's appended row is theirs) are tests.
- **The final check of 600ff3a (three lows).** When a block is offered and `_not_ours` finds the hub's own unfinished rows, readiness has just passed, so they are emptied right there (`_clear` checks everything again itself) and the block goes on; only if that fails is it refused, the words saying when the rows were left ("left when the Edit Method window was open"), never as if the window still were. A block written into the table drops any earlier record, so a later try never calls the hub's own new block "someone's now". A new record resets the minute's wait. Tests: B8 for a write that stopped part-way, C3 (a block written whole, then refused, is kept as whole), C7.

**Release.** Nothing ships to production until phase 0 passes on GC-2 (from a test copy). The switch-over is v9.5.0 (release notes drafted in `docs/release-notes/v9.5.0.md`).

## 29. v9.5.2: say what a step is doing; faster reads; stopped runs; Alerts never gate (2026-12-07)

From Ryan's first full run of Setup part 3 on GC-2 (v9.5.0).

**Progress while a step runs.** The agent says how far a step is as each command file comes
back (`MacroLink.phase`: "Reading ChemStation's table: row 23 of 60", "Putting the lab's table
back: row 20 of 60", "Checking every number: 120 of 400 numbers"), posted from a thread of its
own (`progress.Poster`: the newest words, at most every 2 s, never waited on). A step's
progress rides its control report (`accepted` + `progress`); a hub block's writing and readback
ride the run's report (`state: "progress"`, no state change, kept 60 s in memory). The page
shows the words, the time so far and the usual time (the last time the step took on this GC,
else GC-2's: read 75 s, write 115 s, put back 165 s); past twice the usual time, "Taking longer
than usual. ChemStation may be busy; nothing is wrong unless the GC's PC reports an error."
An error shows only when the GC's PC reports one or the step's own time runs out. A table read
back is one line first ("60 rows read: vial 1 Blank, vial 2 the QC sample, then 58 samples …")
and the table behind "Show the table", in a box of its own that never widens the page.

**`starting`.** For ChemStation's first 60 s, with the GC Hub block in `user.mac` before it
opened, the macro's state is "starting… (the GC Hub macro usually starts about 20 s after
ChemStation opens)", not "didn't start with it".

**Reads checked once.** A command file of reads only (Q) gets a quick pass 1 (header, each
line's kind, END) and the full check once, right before each line runs; its first refused line
stops the file and answers `R` with its tag. A file with any C or P line is checked whole first,
as before, and in a file passed as reads only a line that is no read never runs. The heartbeat
says `skip,qonce`. `GCHubQWhy$` tries the table's cells first. `macroprobe --bench` (read only,
idle GC) times files of 25/75/150 reads of three shapes, and the same lines refused by the
check, so the share of each part per read line is measured on the GC itself.

**A stopped run is never a blank, and never a result.** A blank's trace must reach 80 % of a
full run (the instrument's calibration run, else 8.0 min): decided when the CDF arrives, and
checked again when a stored blank is picked (one that fails is set aside for good: `is_blank` 0,
a review note); the hub's subtraction refuses a blank that stops before 80 % of the sample's run.
A run the agent reported stopped (the hub's abort, "A run was stopped at the PC", "… by an
instrument error") is a sample with status `stopped`: never computed, exported or uploaded,
shown as "Stopped run".

**Alerts never gate remote control; lines by name.** Alerts set up is recommended, never needed:
the trial needs lines 1–5, 7, 8 and the switch 1–5, 7–9 (rules' numbers); while no device has
tested alerts, the Remote control line reminds, never locks. Nothing a person reads names an
internal item number: lines by their title and part ("Next: Allowed at the PC (part 3)").

**From Ryan's first live sequence on GC-2 (2026-12-07).** *The abort waits for the
autosampler:* StopMethod about 2 s after an injection landed in the autosampler's
after-injection steps (the vial stayed in the turret); the log has no clear ALS-idle line
(a normal injection logs no injector activity after RUN; NEWVIAL only at a sequence's load
and after the abort), so an abort waits `abort_wait_s` (cs_settings, default 60, 20-600)
after the injection: the runner queues the hub's Abort (its request's words "Stopping once
the autosampler has put vial N back (m:ss left)", shown on the Run page), phase 0's
abort-test waits the same; later, between runs or before an injection, at once. *Someone's
table:* the agent's refusal carries `table {count, first, seq_on}`; the hub words it as
the rule (`cs_table.words`), offers "Empty ChemStation's table (a copy is kept)" (admin,
`POST /api/admin/instruments/<id>/chemstation/empty-table {expect: {count}}`, control
request `empty-table`: the table still the one shown, a copy in `emptied-table-*.json`,
`check_ready` before and right before DelTabRow), records who (`cs_table_emptied`), retries
the refused run and resumes; "Put that table back" (`put-table-back`, only into an empty
table). No check depends on ChemStation being in front. *A start in stages:* the view's
`start_stage {n, text, since_s, usual_s, slow, action, run_id}` (0 refusal, 1 sent, 2
writing, 3 read back, 4 getting the GC ready, 5 injected), also in the cards' live
summary. *What ChemStation is doing now:* corelog reads `TOP: RT=` and keeps the last
runs' lengths; the block carries `stage`, `run_time_min`, `run_time_at`,
`expected_run_min`, `vial`, `seq_line` (cs_status `RUN_STATUS_KEYS`; the live summary's
`run_status` adds `polled_at`); the status line "Data capture · 6:18 of about 11:36 · vial
1 (Blank)" ticks from the page's read.

**The review of 32cb3c6.** A table over `cb.MAX_ROWS` (200) rows is never emptied (nor kept
by phase 0), a copy must hold every row, the table is read again right before DelTabRow, an
empty/put-back in hand is recorded (`cs_table_op`) and reported after a restart with the
copy's name, put-back takes the newest copy emptied and not back and uses `fix_left`; the
table routes need the GC's name typed (as Abort's) and the hub compares the first rows too. A
queued abort survives a restart (the drain record carries it), goes at once once the run has
left RUN, and a new injection times it again. **A full run (the re-review of b9162fb)** is a
fixed reference, never the GC's recent runs: `pipeline.full_run_ref(inst, method)` → the GC's
own setting for the method (`cs_settings.run_minutes`, minutes 1-240), else the calibration
run's length, else 8.0 min, with its source. Every sample is measured against it at
processing time; one under 80 % is held `short_run` ("Short run: not computed (… a full run
at 8.0 min, from the calibration run)"); the revision's notes record `full_run {min,
source}` and a reprocess reuses it unless `use_current_full_run`. "Compute anyway" (a
confirmation, `allow_short`) records "Computed on purpose though its run ends at X of Y min
(by <name>, <date>)" in the revision's notes and the sample's review note. `_pick_blank`
never demotes a blank: one that fails is skipped for that pick (`blank_skipped` in the
notes); the lasting decision stays at arrival. The replay's `short-run-held` is proven
against each case's own `run_frac` (exactly those under 80 % are held). A copy is marked
`emptying_at` before DelTabRow, and such a copy can go back into an empty table.
`STOPPED_DETAILS` adds ChemStation's own cut-short runs ("sequence stopped during the run",
failed; "closed during the run", unknown).
