# Lane W: LEM down, results wait for approval in batches (spec D19, §23) — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §9c contract first.

> **For agentic workers:** TDD per task: write the test, run it and see it fail for the stated reason, write the least code, run it green, commit (`v9 W: <what>`, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Run pytest with `-p no:cacheprovider`; gate on pytest's own exit (`set -o pipefail`). Booted hubs only through `tests/bootapp.py` (`booted()`), never the real LEM.

**Goal:** while LEM isn't reading a GC, that GC's new results are held (no results-file row, no QBench upload) until a signed-in person approves them in batches (one batch = the samples covered by one QC run), with a required comment.

**Architecture:** schema v5 gains the vetting columns and `vetting_approvals`; `store.GATE_SQL` (the one gate) gains `(vetting_hold=0 OR vetted_at IS NOT NULL)`. `cs_store.vetting` is the data access. `vetting.py` is the service: on/off, the LEM check (`cs_ticker`, 60 s), the hold set inside the pipeline's final transaction, batches, approval. `vetting_api.py` is the Blueprint (page, reads, admin on/off, approve). `static/js/vetting_logic.js` (pure, node-tested) + `vetting_page.js` (DOM) + `templates/vetting.html` + `static/css/vetting.css`.

## Contract notes (decisions against the real code)

1. **Reading = a fresh `last_poll` only; `live` is not read** (review fix 1). LEM's `/api/machines` marks every machine `live: false` that has no fresh push on its live road (`live_presence.merge_machines`; the road was dark for all 17 machines on 2026-10-01), and the review's probe showed a flag that comes and goes switching vetting on and off. A stale or missing `last_poll` turns vetting on at once; no usable answer from LEM, or a list without the GC's machine, gets 30 minutes' grace per GC (`unknown_since` in `settings_kv["vetting_check"]`). Vetting-on/-off alerts: at most one per GC per 30 minutes (dedupe-key prefix `vetting:<iid>:`); every on/off is still an event.
2. **A manual off sticks until LEM is seen reading the GC again.** Otherwise the next 60 s check would turn it straight back on. The check re-arms (auto-on allowed again) once it sees the GC read; this is stored in `settings_kv["vetting_check:<iid>"]` with the unreachable-since stamp (so a restart doesn't reset the 30 min).
3. **`since` and injection times.** `vetting_since` is a UTC stamp (like `qc_only_since`). LEM's `last_poll` is the bench PC's local wall time, read as hub-local (same zone; the hour repeated when daylight saving ends can read an hour off). The "injection at/after `since`" test compares `samples.injection_dt` with `cs_status.to_local(vetting_since)`. Off clears `vetting_since`/`_by`/`_reason` and sets `vetting_ended_at` (QC only's pattern).
4. **Reprocess keeps the hold and the approval**: `hold_on_final` never clears `vetting_hold`/`vetted_at`. A sample made final again (a reprocess, a Replace) while vetting is on is held if it wasn't (a new result while LEM isn't reading). An approved sample stays approved; its reprocessed revision exports as any gated sample's does (one row per revision; approval never writes a second row for a revision that has one).
5. **Backfill and held need both.** `release_backfill` of a still-held sample keeps the release and writes no export row (returns `None`); approving a still-unreleased backfill sample marks it approved and writes no row. Whichever comes second writes the row.
6. **A batch is one GC + one covering QC.** Covering QC = the nearest QC sample injected before (or at, for the QC itself) on that GC: a sample linked to a `qc` run, or with a `qc_verdicts` row, or whose Lab ID is a known QC name (past verdicts, LEM's last-known targets). The QC sample is in its own batch. Samples with no QC before them form a batch with no QC (counts as "not judged"). `approve` takes the ids of one batch (or a single sample); ids from two batches → 400. QC outcome for the batch: the verdict of the QC's current revision, else its newest verdict; `pass` approves plainly, anything else needs `override_qc: true` (409 `reason: "qc"`).
7. **Who approves.** `web_auth.current_name()`; a session with no named person (none, or the admin break-glass session `Admin (break-glass)`) → 403 `reason: "named-person"`. `vetted_by` = `web_auth.actor()`-style `"<name> (<address>)"` is NOT used: the approval stores the name (`approved_by`), the event's `by` is the actor.
8. **Manual on/off lives on the Vetting page** (per GC, admin password), and the run, run setup and instrument pages carry a "Vetting on · N waiting" pill linking to it (`data-vetting-for`, `running_now.js`). (Spec says "on its Run setup / instrument page": the control is one click from both.)
9. **The check never undoes a person's on.** Auto-off applies only to a vetting the LEM check turned on (`vetting_by = "LEM check"`); a person's on stays until a person turns it off.
10. **An empty or `warming` answer from LEM counts as no answer** (the 30-minute rule): LEM restarting with LabCore down answers `{machines: [], warming: true}` and would otherwise turn every GC on at once. A machine missing from a real list has the same grace (review fix 1).
11. **Extra route** `GET /api/samples/<id>/vetting` (the sample page's approval line); `/api/samples/<id>/metadata` and `/api/files` rows carry `vetting: {held, approved}`.
12. **`vetting_approvals` is the audit**: `purge.RECORD_COLUMNS` (new fate) keeps its row untouched and it never keeps a sample from being purged.

13. **Review fixes (2026-12-02):** (1) above; (2) the switch is on the Vetting, instrument and Run setup pages (`vetting_toggle.js`) and the sidebar item is always there; (3) `approve` refuses a sample that is not final or has a job queued/running (409 `not-ready`), and while vetting is on any new revision of an approved sample (reprocess, Replace) takes the approval back (`cs_store.vetting.rehold`; the record stays); (4) the history import applies `hold_on_final` in its transaction; (5) `qc_problem`: a QC more than 24 h before the batch's **latest** result (stricter than "first": any result it no longer vouches for) or before the GC's last calibration save counts as no QC; (6) the overview is one connection, flags and run links one query each (300 held samples: 1 connection, ≤ 60 statements); (7) Roll back to a pre-v9 version lists "N results wait for approval (vX has no vetting: they and every new result would go out unchecked)" as busy. Nits: the hand-off key in turn_off's transaction; the break-glass check by sign-in method `admin`; `last_poll`'s time domain documented; "sent before" = newest 200 + total; the cuts table stacks below 760 px.

Status: W1–W12 done (commits `v9 W: …` on `v9/W`); the coordinator's refinements (batches however the GC ran; the pop-up with a required comment and the signed-in owner, no password; `vetting_approvals`) are part of W1, W6, W7, W8 and W10.

## Tasks

### W1 Schema: vetting columns, `vetting_approvals`, event kinds, the gate
- Files: `store.py`, `tests/store/test_store_v5.py`, `tests/store/test_store.py`
- Failing tests: `NEW_TABLES` gains `vetting_approvals`, `NEW_COLUMNS` gains `samples` {vetting_hold, vetted_at, vetted_by, vetting_approval_id} and the four `instruments.vetting_*`; `V5_EVENT_KINDS` + `vetting_on`, `vetting_off`, `vetting_approved`; `test_is_gated` gains held/approved/backfill+held cases and `GATE_SQL` equality; v8.3.0's store still starts on the new v5 database (and its gate ignores the hold: the premise of the DEPLOY.md warning).
- Code: the v5 step's ALTERs + CREATE TABLE; `REQUIRED_COLUMNS`; `EVENT_KINDS`; `GATE_SQL`; `samples.UPDATABLE` covers the new columns.
- Commit: `v9 W: schema v5 gains vetting columns, vetting_approvals and the vetting gate`

### W2 Every gate user follows the hold
- Files: `pipeline.py` (`release_backfill`, `export_to_lims` message), `instrument_admin.py`, `app.py` (`_gate_reason`, `/api/files` rows, metadata), `tests/pipeline/test_vetting_gate.py`, `tests/test_vetting_gate_routes.py`
- Failing tests: a held final sample: `is_gated` False, `export_to_lims` refused with the approval words, `release_backfill` of a held backfill sample keeps `released_at` and writes no row; `_gate_reason` = "Waiting for approval: LEM wasn't reading this GC (Vetting page)"; booted hub: `POST /api/qbench-upload` of a held sample → 409 naming that reason; `/api/files` rows carry `vetting: {held, approved}`.
- Commit: `v9 W: every gate user follows the vetting hold`

### W3 `cs_store.vetting`, `vetting.status/turn_on/turn_off`, events and alerts
- Files: `cs_store.py`, `vetting.py`, `alerts_text.py`, `alerts.py` (`_click` → `/vetting` for vetting events), `static/js/alerts_settings.js`, `tests/chemstation/test_vetting_state.py`, `tests/chemstation/test_alerts_text.py`, `tests/js/alerts_settings.test.js`
- Failing tests: turn_on sets since/by/reason, writes `vetting_on`, queues a `vetting-on` alert ("GC-2: LEM isn't reading it" / "New results wait for approval in the hub.", high), live kind `vetting`; a second turn_on is a no-op; turn_off clears, sets ended_at, `vetting_off`, alert default; turn_off approves nothing (held samples stay held, no export row); no alert text contains a Lab ID (hostile facts).
- Commit: `v9 W: vetting on/off per GC, its events and alerts`

### W4 The hold, inside the final transaction
- Files: `vetting.py` (`hold_on_final`), `pipeline.py` (`_write_final`), `tests/pipeline/test_vetting_hold.py`
- Failing tests: vetting on → the Worker's final write sets `vetting_hold` and writes no export row; `hold_on_final` runs inside the write transaction (`conn.in_transaction`) and a failure in it rolls the final back (status not final, no row); injection at/after since → held; vetting off and earlier injection → not held, row written; reprocess of a held sample keeps the hold (no row); reprocess of an approved sample keeps the approval and writes exactly one row for the new revision.
- Commit: `v9 W: a result made final while vetting is on is held in the same transaction`

### W5 The LEM check (auto on/off) and the ticker
- Files: `lem_machines.py` (`reading(payload, uid)`), `vetting.py` (`check_lem`), `cs_ticker.py`, `tests/chemstation/test_vetting_check.py`, `tests/chemstation/test_cs_ticker.py`
- Failing tests: parser (live bool/None, last_poll naive or aware, junk → None, machine missing); auto-on on stale `last_poll` with since = last_poll; on when LEM unreachable ≥ 30 min (since = first failure), not before; `live: false` turns on only when the road was seen live within 24 h; auto-off only when reading AND nothing waits (never while waiting); manual off sticks until reading is seen; GCs without a LEM machine are never touched; ticker calls it every 60 s.
- Commit: `v9 W: the LEM check turns vetting on and off (every 60 s)`

### W6 Batches and "sent before"
- Files: `vetting.py` (`batches`, `sent_before`, `waiting_count`), `tests/chemstation/test_vetting_batches.py`
- Failing tests: held samples grouped by the nearest QC before them (hand-run and hub-sequence alike; the hub sequence named when linked); the QC itself in its batch; no QC before → batch with `qc: None`, `needs_override`; verdict pass/fail/no-verdict shown with cuts against last-known limits; `sent_before` lists exported samples injected at/after since; approved samples leave the batches.
- Commit: `v9 W: held results grouped into batches by the QC that covers them`

### W7 Approval
- Files: `vetting.py` (`approve`), `cs_store.py`, `tests/chemstation/test_vetting_approve.py`
- Failing tests: one transaction writes a `vetting_approvals` row + vetted_at/by/approval_id + one export row per gated sample; a repeat is refused (409 `not-waiting`), never a second row; QC failed / not judged / no QC → 409 `qc` without `override_qc`, allowed with it (`qc_overridden=1`); comment 3–500 required (400); no named person → 403; backfill+held approved writes no row until released; approval changes no result revision and no verdict; ids from two batches → 400; `vetting_approved` event; live published.
- Commit: `v9 W: approve a batch with a comment, as the signed-in person`

### W8 Routes, live and route fates
- Files: `vetting_api.py`, `app.py` (register, `/api/live` `vetting`), `live.py` (kind `vetting`, `poll(vetting=)`), `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md`, `tests/chemstation/test_vetting_api.py`, `tests/test_live*.py` as needed
- Failing tests (bare Flask + the Blueprint): `GET /api/vetting` shape; admin on/off needs the password (403 without), 400 without a reason for on; approve: 403 without a named person / break-glass, 400 bad comment, 409 qc, 200 ok; cross-site POST 403 (booted); route fates table rows; `/api/live` carries `vetting`.
- Commit: `v9 W: vetting routes, live summary and route fates`

### W9 Samples show the hold and the approval
- Files: `static/js/samples_logic.js` (`rowStatus`: "Waiting for approval", fix → `/vetting`), `static/js/samples_page.js` (header line: approved by/when/comment), `app.py` (`/api/samples/<id>/metadata` `vetting`), `tests/js/samples_logic.test.js`, `tests/test_vetting_gate_routes.py`
- Commit: `v9 W: the Samples page shows a held result and its approval`

### W10 The Vetting page and the sidebar
- Files: `templates/vetting.html`, `static/js/vetting_logic.js`, `static/js/vetting_page.js`, `static/css/vetting.css`, `templates/_shell.html` + `static/js/shell.js` or `running_now.js` (the "Vetting · N waiting" item, shown while N > 0), run/instrument page links, `tests/js/vetting_logic.test.js`
- Failing node tests: batch title/summary words, QC line (pass/fail/not judged and why, cuts), the pop-up model (red warning + tick when the QC failed/not judged), comment rule (3–500, mirrors Python), the sidebar text.
- Commit: `v9 W: the Vetting page, its approval pop-up and the sidebar count`

### W11 Selenium smoke
- Files: `tests/test_ui_vetting_smoke.py`
- Test: booted hub with held samples in two batches (one passing QC, one failed); the page lists them; approve the passing batch with a comment; the failed one needs the tick; both themes at 1440 and 390 px, no sideways scroll, AA; screenshots to `GC_UI_SHOTS`.
- Commit: `v9 W: Vetting page smoke test`

### W12 Docs
- Files: `DEPLOY.md` (what vetting is, how to approve, the v8.4.0 rollback warning), `docs/release-notes/v9.0.0.md` (one plain bullet + the rollback line), `tests/test_deploy_docs*.py` if one pins sections
- Commit: `v9 W: DEPLOY.md and release notes for vetting`

## Suggested CLAUDE.md lines (lane R owns CLAUDE.md)

- **LEM-down vetting** (v9 lane W; spec D19, §23) — `vetting.py`: while LEM isn't reading a GC (the ticker's `check_lem` every 60 s: `last_poll` older than 30 min; or, after 30 min of grace, LEM unreachable or not listing the machine; LEM's `live` flag is not read; at most one vetting alert per GC per 30 min; or an admin, on the Vetting, instrument or Run setup page), a result made final is held (`samples.vetting_hold`, set by `hold_on_final` inside `pipeline.Worker._write_final`'s transaction and the history import's, before the export decision; a new revision of an approved sample while vetting is on is held again) and `store.GATE_SQL`'s `(vetting_hold=0 OR vetted_at IS NOT NULL)` keeps it out of the results file and QBench. `/vetting` (`vetting_api.py`, `vetting_page.js` over `vetting_logic.js`) lists held results in batches by the nearest QC before them (no valid QC when it ran > 24 h before them or before the last calibration save); `POST /api/vetting/approve` (session, no admin password; a named person, never the break-glass sign-in method; a 3–500 character comment; `override_qc` when the QC failed/wasn't judged/isn't valid; only final results with no job queued) writes a `vetting_approvals` row, the samples' approval and their export rows in one transaction. `/api/live` carries `vetting {iid: {on, waiting}}` (the always-present sidebar item's count). Roll back to a pre-v9 version lists waiting results as busy; DEPLOY.md: after such a rollback every new result goes out unchecked and held ones on a reprocess, Write fresh or QBench upload.
