# Lane H: Hub protocol and services — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §2–§7 contracts first. Needs lanes S and P merged.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Work in your own worktree off `feat/chemstation-bridge` after S and P merged. Run every pytest with `-p no:cacheprovider`; gate commits on pytest's own exit status (`set -o pipefail`).

**Goal:** the hub side of v9: the agent protocol (`/api/agent/chemstation/*`), the heartbeat block and answer, `X-GC-Run`, sequences and the gate, QC verdicts and QC only, ntfy alerts, LabVision, the run setup checklist, the ticker, the hub read/admin routes, live, route fates, and one booted-hub proof.

**Order note:** the brief's order is kept where imports allow. `alerts` and `run_setup` come before `sequences` (the gate needs `run_setup.control_ok`, which needs `qc_check.limits/pairing` and `alerts.ready`), so every task's imports are real when it runs. The QC verdict, QC only and the ticker come after `sequences`, as in the brief.

## Contract notes

Each is a gap or clash between the master's contracts and the real code (or between two contracts), with what this lane does.

1. **Times (master §4 "Times" ruling).** `samples.injection_dt` has a space, not a `T` (`pipeline._submit` stores `inj.isoformat(sep=" ")`). Lane H normalises every naive-local time it compares or stores with `store.local_dt(...)`: agent event `at`, `since_local`, the bounds from `qc_gate.samples_before_bounds`, LEM's `last_qc_at` (helpers `cs_status.local_text`, `to_local`). Every `*_at` lane H writes is UTC (`cs_status.iso`). A run's `started_at`/`ended_at` come from the agent's report `at`, read as hub-local and converted to UTC (`cs_status.agent_local_to_utc`), so an offline report keeps its real time; a `go` stamps `started_at` with the hub's clock until the `started` report replaces it (the lost-go timer needs it). The run-link fallback converts the run's UTC back to hub-local before comparing with `injection_dt`.
2. **`cs_store` lacks three reads lane H needs.** Task H2 adds them inside lane S's classes, each only if absent: `timeline.max_seq(iid, *, db=None) -> int` (−1 when none; only events newer than this pause or alert, so a re-sent batch never pauses twice), `runs.by_sample(sample_id, *, db=None) -> dict | None` (the run a sample is linked to; `on_final` and "samples before a failed QC"), `verdicts.list_for(iid, *, limit=20, db=None) -> list[dict]` (newest first; the QC view).
3. **`timeline.add_many` row keys.** The wire uses `seq/from/to`, the table `agent_seq/from_state/to_state`; lane S accepts both (its note 5) and raises `ValueError` for a malformed event, so lane H's `_clean_events` drops unknown kinds and unreadable times first (acked, not stored) and passes every row in both spellings. `timeline.stats` counts a run start as a `state` event into `RUN` and an end as one out of `RUN` (lane S note 6): `CsHub.ready()` seeds exactly that. `timeline.prune(older_than=)` compares `received_at` (UTC): the ticker passes a UTC stamp. An empty batch acks the highest stored seq, 0 when none (as lane S's `add_many`).
4. **The heartbeat (lane A's seams).** `cs_config` is `{"enabled", "instrument", "dde_service", "stuck_minutes"}` (the agent keeps `stuck_minutes` in memory), or null when the run setup settings were never saved: `cs_instrument.get` gives the defaults for a NULL column, so `heartbeat_answer` reads the raw `instruments.cs_settings` column. The agent always sends a `chemstation` block, `{"bridge": "disabled", ...}` while its bridge is off; it is stored like any other (run setup item 1 counts it as not on: lane P).
5. **Spec §8's ".D folder" check.** `X-GC-Filename` is a base name only (`agent/gc_agent/client.py` line 207), so lane A also sends `X-GC-Run-Folder: <data file>.D` (URL-quoted) when its match came from the CDF's parent folder. The hub links on `X-GC-Run` when the run belongs to the token's instrument, has no sample yet, and the uploaded file's stem equals the run's `data_file`, or the unquoted folder equals `data_file + ".D"`, or the CDF's Lab ID equals the run's `name` (all case-insensitive). Otherwise the header is ignored and the name + time fallback runs. `pipeline.submit` gains `run_folder=None` beside `run_id=None`, and `cs_status.link_sample` a `run_folder=None` keyword.
6. **The gate never touches the network inside its transaction.** `qc_check.limits(..., fetch=False)` means "memory or the last good `lem_qc:<uid>` only"; `qc_check.pairing` gains a `fetch=None` keyword passed through. `run_setup.control_ok` (the gate's path) uses `fetch=False`; `run_setup.checklist` (the page) fetches.
7. **Errors.** `sequences.Refused` is defined in `cs_status` with `NotFound(LookupError)` and `BadRequest(ValueError)` and re-exported by `sequences` (`sequences.Refused is cs_status.Refused`), so every lane H module raises the same three without import cycles. Routes map them to 409 `{error, reason}`, 404, 400; `cs_settings.CsSettingsError` to 400 `{error, field}`. Lane S raises `KeyError` for a write naming a missing row (its note 8): lane H checks existence first and raises `NotFound`, so a `KeyError` reaching a route is a bug (a 500), never a 404. Routes handle `NotFound`, not `LookupError`, for the same reason.
8. **One way to alert.** `cs_status.alert(iid, event, facts, *, dedupe_key=None, db=None, now=None)` calls `alerts.enqueue` in a `try`, logs and returns `None` on any failure. Every service calls it only after its commit. `alerts.enqueue` writes an `alert_outbox` row even when ntfy has no topic (lane R's e2e reads the row); the Sender then marks such rows `failed` ("ntfy is not set up (no topic)") with no extra notification. An event turned off in Settings → Alerts still gets its row (so `dedupe_key` holds) and is marked `failed` at once ("turned off").
9. **`outbox.retry` must increment `tries`.** The Sender's schedule (30 s, 2 min, 10 min, 30 min, then failed + one notification) reads `tries` before each retry. The H8 test asserts the progression, so a lane S `retry` that does not count fails there.
10. **`instrument_name` in a `go`** is `cs_status.cs_name(inst)`: the new `cs_settings.cs_inst_name` (ChemStation's own name for the GC; lane P adds it to `DEFAULTS`/`clean`) or else the hub's display name. Run setup's `inst_name` fact is the same helper, so item 2 compares ChemStation's `_InstName$` with what a go will send; when they differ, lane P's item 2 offers `use-cs-name` and the page saves `{settings: {cs_inst_name: <block inst_name>}}` through the settings route (`cs_settings.clean`). The spec §14 sidebar run-setup count is dropped from v9.0.0 (no work here).
11. **`start()` refuses more than the gate.** Besides the gate's holds (control-off, qc-only first), `start` refuses `agent-offline` (no heartbeat in 90 s, `live.agent_liveness`), `bridge` (block missing or not `ok`), `gc-busy` (`method_on` or `sequence_on` is 1), `busy` (another active sequence), `no-draft` and `check` (the checks' first error), per spec §7.
12. **Lane R's e2e must seed checklist items 3 and 5.** `start` needs `control_ok`, i.e. items 1, 2, 3, 5 and 8 passing for real. Its test seeds 7, 9 and the switch only; item 3 needs a run start and end in `cs_timeline`, item 5 needs `qc_check.PAIRING_KEY` and the stored limits (`qc_check.LIMITS_KEY`). `tests/chemstation/lane_h_helpers.py` `CsHub.ready()` shows exactly what to seed; without it `draft/start` answers 409 `control-off`.
13. **QC-only inserts keep their order.** Spec §11 says "at the front of the waiting runs"; a later QC batch inserted at the very front would run before a CAL inserted earlier. Lane H inserts after the last waiting run with `added_in_qc_only = 1`, else at the first waiting run (`sequences.qc_only_position`). "Put back in the queue" uses the same place and reuses a sample's original vial when no other name uses it.
14. **`ran` on a QC run does not settle it.** `resolution` is set to `ran` only for non-QC runs; a QC run marked "it ran" goes to `ended` with `resolution None`, so the gate still waits for its verdict (no action passes a QC by hand).
15. **Processing pause does not stop the ticker or the Sender.** `HubRuntime.pause/resume` stop the Worker, exporter and maintenance only; alerts, request expiry and the 2-minute start timeout keep running. `HubRuntime.stop` stops both.
16. **A starting sequence that times out** goes back to `draft` (`pause_reason = "no-answer"`); if a draft already exists (`sequences_one_draft`) or it is a QC-only carrier, it is cancelled instead.
17. **LabVision (spec §21 q6 open).** `labvision.D2887_TESTS = ("D2887",)` until phase 0 names LabVision's test names; each is sent as a repeated `test=` parameter. A 401/403 answers `{"samples": [], "source": "unavailable", "error": "LabVision asked for a sign-in, so the hub can't list its samples yet."}`; storing a read-only key is deferred. `LABVISION_URL` (env) wins over the `labvision_url` setting, like `LEM_URL`; conftest and `tests/bootapp.py` point it at a closed port.
18. **Spec §15's `…/chemstation/requests/<id>`** is not in the master §7 table; lane H serves the list only.
19. **Live.** `sequence` and `qc` events carry `{"instrument_id"}` and, like `instrument`, add that id to `/api/live`'s `instruments`; `kinds` names them. `live.poll` gains `chemstation=` (a callable, memory only). `cs_status.live_summary()` is filled by `note_live` (heartbeat, events, decisions) and by the ticker's `cs_status.refresh_live` every 15 s (so it is right after a hub restart).
20. **The control-enabled switch** is `run_setup.save_settings(iid, body, *, by, db)` (behind `/chemstation/settings`, body `{"settings": {...}, "control_enabled": bool}`): turning it on is refused (409 `checklist`) until items 1–9 are done; turning it off always works.
21. **`settings.ADMIN_KEYS` gains `labvision_url`,** so `static/js/settings_logic.js`'s mirror gains it too (`tests/test_results_settings_pages.py` pins them equal) and `templates/settings.html` bumps that script's `?v=`. Lane U edits `settings.html` too: merge both changes.
22. **The lease (spec rev 3, D17): which runs are in it.** `leased_at` alone cannot say which runs are in the agent's *current* lease (it is "first leased" and survives older leases). Because any hub answer voids the agent's lease, the hub mirrors that: on every `/next` answer it clears `leased_at` on the waiting runs that are not in the new lease (all of them on a `hold`/`stop`, together with `sequences.lease_expires_at`). So "waiting runs with `leased_at` set" is exactly the agent's lease, and `lease_view` reads it. A run kept in consecutive leases keeps its `data_file`; a run that dropped out and is leased again gets attempt + 1 and a new name (the old one was never started: offline reports always arrive before `/next`). An empty lease (the go run is a QC, a trial, QC only before a sample) stores `lease_expires_at = NULL` and answers `null`.
23. **A lost `go` is re-sent.** The agent never asks `/next` with a run starting or in flight and delivers its reports first, so a `/next` (not `restarted`) that finds the gate at `run-in-progress` because a run is still `starting`, while the status block shows no run in flight (`run` null or another id), means the `go` answer was lost. The hub answers `go` again for that same run (same attempt and `data_file`) with a fresh lease, instead of holding forever (no resolve action exists for a `starting` run).
24. **Alert text for the lease.** Master §3.7's `EVENTS` literal has no event for "GC-2 ran N runs while the hub was unreachable"; lane P's plan adds `"offline-runs": "default"` (its note 13). Lane H sends `offline-runs` (facts `instrument`, `runs`) at the first `/next` after offline reports, `dedupe_key = "offline-runs:<seq_id>:<lease_expires_at>"` (one per sequence and offline period; H0 checks the event exists). The agent-offline alert passes the lease as `vial` (the lease's last vial; lane P words it "may run on its own up to vial N, then waits") and `runs`; "the AF26" is not an allowed fact, so the QC's name is left out. `person` facts are the signed-in name only (`"Ryan (10.0.0.5)"` → `"Ryan"`), as lane P's note 13 asks.
25. **A report for a removed leased run** (removed while the agent was live, then run offline from its old lease) is 409 `stale attempt` per contract §5 (waiting runs only); its CDF still links through `X-GC-Run` (`_header_run` does not look at the state).

**Answers lane H serves (for lane U and lane R):**

- `GET /api/sequences/<id>` and every sequence-changing admin route: `{"sequence": {...row, "instrument_name"}, "runs": [{...row, "verdict": null | {"id", "outcome", "reason", "cuts", "at", "revision"}}], "gate": null | {"decision", "reason", "run_id", "item", "late"}, "eta": null | eta.estimate(...), "rack": {"tray_size", "blank_vial", "qc_vial", "cal_vial"}, "agent_live": bool, "lease": null | {"through_run_id", "through_vial", "run_ids", "expires_at"}}` (`lease` only while the agent is silent and its lease is unexpired: "may run on its own up to vial N"). Draft rows: send `vial` only for a typed (pinned) vial. `edit_runs` answers 409 `leased` for a remove or move touching a leased run while `lease` is shown.
- `GET /api/instruments/<id>/sequences?state=&limit=`: `{"sequences": [rows], "draft_id", "active_id"}`.
- `GET /api/instruments/<id>/chemstation`: `{"instrument_id", "block", "seen", "age_s", "live", "state", "since", "time_in_state_s"}`.
- `GET /api/instruments/<id>/qc`: `{"instrument_id", "instrument_name", "qc_only", "qc_only_ended_at", "verdicts", "failed", "samples_before_fail", "pairing", "ever_matched", "limits", "batch", "cal_runs", "calibration"}` (H20).
- `GET /api/instruments/<id>/run-setup`: `{"items", "done", "total": 10, "trial", "trial_allowed", "control_enabled", "settings"}`.
- `GET /api/alerts/settings`: `{"server", "topic", "has_token", "events", "test_sent_at", "subscribe_url"}` (never the token).
- Pages `/instruments/<id>/run` and `/run-setup` render `run.html` / `run_setup.html` with `app_version`, `nav="instruments"`, `instrument_id`, `instrument_name`, `page` (`"run"` / `"run-setup"`); an unknown id renders `instrument_missing.html` with 404.

## Files

- Create: `cs_status.py`, `cs_control.py`, `sequences.py`, `qc_check.py`, `alerts.py`, `labvision.py`, `run_setup.py`, `cs_ticker.py`, `chemstation_api.py`, `sequences_api.py`
- Modify: `cs_store.py` (three reads, H2), `lem_machines.py` (shared fetch, H1), `ingest_api.py` (heartbeat block and answer, `X-GC-Run`), `pipeline.py` (`submit(..., run_id=None)`, `_link_run`), `web_auth.py` (`AGENT_CS_PREFIX`), `app.py` (register Blueprints, `_NON_ACTIVITY_PATHS` prefix, `/api/live` `chemstation`, `labvision_url` check), `hub.py` (ticker, Sender, `on_final` chain, stop), `live.py` (kinds, `poll(chemstation=)`), `diagnostics.py` (`ntfy`, `alerts_ntfy` values), `settings.py` (`labvision_url`), `static/js/settings_logic.js` + `templates/settings.html` (the mirror and `?v=`), `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md` (route fates), `tests/test_route_fates.py` (`OPEN_PREFIXES`), `tests/conftest.py` and `tests/bootapp.py` (`LABVISION_URL`)
- Test (all new, in `tests/chemstation/`): `lane_h_helpers.py`, `test_lane_h_preflight.py`, `test_lem_fetch_shared.py`, `test_cs_store_additions.py`, `test_cs_status.py`, `test_cs_events.py`, `test_run_link.py`, `test_cs_control.py`, `test_alerts.py`, `test_alerts_sender.py`, `test_qc_limits.py`, `test_run_setup.py`, `test_sequences_draft.py`, `test_sequences_start.py`, `test_sequences_next.py`, `test_sequences_lease.py`, `test_sequences_report.py`, `test_sequences_edit.py`, `test_cs_problem_events.py`, `test_qc_verdict.py`, `test_qc_rejudge.py`, `test_qc_only.py`, `test_sequences_tick.py`, `test_labvision.py`, `test_agent_routes_auth.py`, `test_chemstation_api.py`, `test_sequences_api_reads.py`, `test_sequences_api_admin.py`, `test_cs_ticker.py`, `test_hub_wiring.py`, `test_live_chemstation.py`, `test_diagnostics_ntfy.py`, `test_hub_wiring_boot.py`

---

### Task H0: Preflight: every contract name lane H calls exists

**Files:**
- Test: `tests/chemstation/test_lane_h_preflight.py`

- [ ] **Step 1: Write the test**

```python
"""Lane H calls lanes S and P only through the master plan's contracts (§2-§4).
If a lane shipped another name, this fails first and says which; fix the
call sites in lane H to the shipped name only after checking the master."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONTRACT = {
    "cs_store": [
        "SEQ_STATES", "ACTIVE", "RUN_STATES", "REQUEST_OPS", "REQUEST_STATES", "OUTBOX_STATES",
        "cs_instrument.get", "cs_instrument.set_settings", "cs_instrument.set_control",
        "cs_instrument.set_trial", "cs_instrument.start_qc_only", "cs_instrument.end_qc_only",
        "agent_cs.record", "agent_cs.get",
        "sequences.create", "sequences.get", "sequences.draft_for", "sequences.active_for",
        "sequences.list_for", "sequences.update", "sequences.delete_draft",
        "runs.list_for", "runs.get", "runs.replace_all", "runs.insert", "runs.move", "runs.update",
        "runs.used_vials", "runs.by_data_file", "runs.link_candidates",
        "verdicts.add", "verdicts.update", "verdicts.first_for_sample", "verdicts.first_for_run",
        "verdicts.for_sample", "verdicts.latest_first", "verdicts.last_pass",
        "verdicts.no_verdict_in_active",
        "requests.add", "requests.get", "requests.take_next", "requests.update", "requests.expire",
        "requests.cancel_undelivered", "requests.list_for", "requests.last_by_op",
        "timeline.add_many", "timeline.list_for", "timeline.stats", "timeline.prune",
        "inventory.replace", "inventory.names", "checklist.set", "checklist.get",
        "outbox.add", "outbox.due", "outbox.sent", "outbox.retry", "outbox.failed"],
    "cs_rules": ["valid_method", "valid_sample_name", "valid_data_file", "valid_vial",
                 "valid_dde_service", "valid_instrument_number"],
    "cs_settings": ["DEFAULTS", "RESULT_COLUMNS", "CsSettingsError", "clean", "from_row",
                    "default_qc_column", "qc_columns_for"],
    "sequence_rules": ["RUN_KINDS", "REUSABLE", "MAX_RUNS", "assign_vials", "vial_for_insert",
                       "data_file_name", "split_paste", "parse_csv", "check_runs"],
    "gate": ["RunFact", "GateFacts", "Decision", "settled", "all_settled", "next_waiting", "decide",
             "MAX_LEASE", "lease"],
    "qc_gate": ["Spec", "QcSpecs", "Verdict", "parse_qc_specs", "judge", "pairing_check",
                "samples_before_bounds"],
    "eta": ["DEFAULT_CYCLE_MIN", "FALLBACK_CAP_MIN", "cycle_minutes", "estimate"],
    "alerts_text": ["EVENTS", "ALLOWED_FACTS", "compose"],
    "run_setup_rules": ["ITEMS", "CONTROL_ITEMS", "items", "control_gate", "trial_allowed"],
}
V5_EVENT_KINDS = ("cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked",
                  "cs_trial", "sequence_started", "sequence_paused", "sequence_resumed",
                  "sequence_cancelled", "sequence_finished", "sequence_edited", "run_resolved",
                  "qc_verdict", "qc_failed", "qc_only_started", "qc_only_ended")


@pytest.mark.parametrize("module", sorted(CONTRACT))
def test_contract_names_exist(module):
    mod = importlib.import_module(module)
    missing = []
    for dotted in CONTRACT[module]:
        obj = mod
        for part in dotted.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                missing.append(dotted)
                break
    assert not missing, f"{module} lacks {missing} (master plan §3/§4)"


def test_event_kinds_and_schema_version():
    import store
    assert store.SCHEMA_VERSION == 5
    assert set(V5_EVENT_KINDS) <= set(store.EVENT_KINDS)


def test_alert_events_lane_h_sends_are_known():
    import alerts_text
    for event in ("qc-failed", "sequence-paused", "qc-late", "qc-no-limits", "agent-offline",
                  "pc-used", "agent-restarted", "sequence-started", "sequence-finished",
                  "qc-only-ended", "test"):
        assert event in alerts_text.EVENTS, event


def test_the_ran_offline_event_exists():
    """Contract note 24: lane P adds it; if this fails, ask for it (lane H's
    calls are logged and dropped until then, nothing else breaks)."""
    import alerts_text
    assert alerts_text.EVENTS.get("offline-runs") == "default"


def test_the_cs_inst_name_setting_exists():
    """Contract note 10: lane P's cs_settings carries ChemStation's own name."""
    import cs_settings
    assert "cs_inst_name" in cs_settings.DEFAULTS


def test_lease_columns_exist():
    import store
    assert {"lease_expires_at"} <= set(store.REQUIRED_COLUMNS["sequences"])
    assert {"leased_at", "offline"} <= set(store.REQUIRED_COLUMNS["sequence_runs"])
```

- [ ] **Step 2: Run it**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_lane_h_preflight.py -q`
Expected: PASS once S and P are merged. A FAIL names the missing contract; stop and check the master before writing any lane H code.

- [ ] **Step 3: Commit**

```bash
git add tests/chemstation/test_lane_h_preflight.py
git commit -m "v9 H: preflight test for the S and P contracts lane H calls

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H1: `lem_machines` shares its bounded fetch (GET JSON and POST)

**Files:**
- Modify: `lem_machines.py`
- Test: `tests/chemstation/test_lem_fetch_shared.py`

- [ ] **Step 1: Write the failing test**

```python
"""qc_check, labvision and alerts reuse lem_machines' fetch rules (no proxy, no
redirects, hard deadline, size cap, gc-hub User-Agent) through fetch_bytes /
fetch_json. lem_machines.fetch keeps its behaviour (tests/test_lem_machines.py)."""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lem_machines  # noqa: E402


class Echo:
    def __init__(self):
        self.seen = []
        self.code = 200
        self.delay = 0.0
        echo = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                echo.seen.append((self.command, self.path, self.headers, body))   # case-insensitive
                if echo.delay:
                    time.sleep(echo.delay)
                data = json.dumps({"ok": True, "path": self.path}).encode()
                self.send_response(echo.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = _answer
            do_POST = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def echo():
    e = Echo()
    yield e
    e.close()


def test_fetch_json_gets_with_the_hub_user_agent(echo):
    body = lem_machines.fetch_json(echo.url + "/api/samples?start=2026-12-01")
    assert body == {"ok": True, "path": "/api/samples?start=2026-12-01"}
    method, path, headers, _ = echo.seen[0]
    assert method == "GET" and headers["User-Agent"].startswith("gc-hub/")


def test_fetch_bytes_posts_with_extra_headers(echo):
    raw = lem_machines.fetch_bytes(echo.url + "/topic", method="POST", data=b"hello",
                                   headers={"Title": "GC-2: test", "Priority": "default"})
    assert json.loads(raw)["ok"] is True
    method, path, headers, body = echo.seen[0]
    assert (method, path, body) == ("POST", "/topic", b"hello")
    assert headers["Title"] == "GC-2: test" and headers["User-Agent"].startswith("gc-hub/")


def test_a_non_200_raises(echo):
    echo.code = 500
    with pytest.raises(Exception):
        lem_machines.fetch_bytes(echo.url + "/x")


def test_the_deadline_holds(echo):
    echo.delay = 3.0
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        lem_machines.fetch_json(echo.url + "/slow", timeout=0.5)
    assert time.monotonic() - t0 < 2.0


def test_unreadable_is_public(echo):
    assert lem_machines.Unreadable is lem_machines._Unreadable
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_lem_fetch_shared.py -q`
Expected: FAIL with `AttributeError: module 'lem_machines' has no attribute 'fetch_json'`.

- [ ] **Step 3: Implement**

In `lem_machines.py`, replace the whole function `_fetch_once` and the whole function `fetch` with:

```python
def _request_once(url: str, method: str, data, headers, timeout: float, max_bytes: int,
                  holder: _Sockets) -> bytes:
    """One request; the body bytes of a 200 answer, else ``_Unreadable`` (or
    the urllib error for a 4xx/5xx)."""
    deadline = time.monotonic() + timeout
    hdrs = {"Accept": "application/json", "User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with _opener(holder).open(req, timeout=timeout) as resp:
        mitigated = resp.headers.get("cf-mitigated")
        if resp.status != 200 or mitigated:
            raise _Unreadable(f"HTTP {resp.status}, cf-mitigated={mitigated!r}")
        length = resp.headers.get("Content-Length")
        if length and length.isdigit() and int(length) > max_bytes:
            raise _Unreadable("answer too large")
        chunks, total = [], 0
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("read deadline")
            chunk = resp.read1(65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise _Unreadable("answer too large")
        if getattr(resp, "length", None):
            raise _Unreadable(f"answer ended {resp.length} bytes short")
    return b"".join(chunks)


def fetch_bytes(url: str, *, method: str = "GET", data: Optional[bytes] = None,
                headers: Optional[Mapping] = None, timeout: float = TIMEOUT_SECONDS,
                max_bytes: int = MAX_BYTES) -> bytes:
    """One request to ``url`` under this module's rules (no proxy, no
    redirects, ``User-Agent: gc-hub/<version>``, at most ``max_bytes``),
    ending within ``timeout`` whatever the server does (v9: shared by
    ``qc_check``, ``labvision`` and ``alerts``). Raises on any failure."""
    holder = _Sockets()
    box: dict = {}

    def run():
        try:
            box["ok"] = _request_once(url, method, data, headers, timeout, max_bytes, holder)
        except BaseException as exc:  # handed to the caller
            box["err"] = exc

    worker = threading.Thread(target=run, name="lem-fetch", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        holder.abort()                # ends the stuck read; the thread exits
        raise TimeoutError(f"no complete answer within {timeout} s")
    if "err" in box:
        raise box["err"]
    return box["ok"]


def fetch_json(url: str, *, timeout: float = TIMEOUT_SECONDS, max_bytes: int = MAX_BYTES):
    """``fetch_bytes`` of a GET, parsed as JSON (``_Unreadable`` if it is not)."""
    raw = fetch_bytes(url, timeout=timeout, max_bytes=max_bytes)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _Unreadable(f"not JSON: {type(exc).__name__}") from None


def fetch(base_url: str, timeout: float = TIMEOUT_SECONDS, max_bytes: int = MAX_BYTES):
    """One GET of ``<base_url>/api/machines`` → ``(machines, flags)``, ending
    within ``timeout`` whatever the server does. Raises on any failure
    (``_Unreadable`` for a bad answer, ``TimeoutError`` at the deadline)."""
    payload = fetch_json(base_url + PATH, timeout=timeout, max_bytes=max_bytes)
    return normalise(payload), flags(payload)


Unreadable = _Unreadable          # v9: callers outside this module catch it by this name
```

- [ ] **Step 4: Run the new test and the old LEM tests**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_lem_fetch_shared.py tests/test_lem_machines.py tests/instruments_admin/test_lem_route.py -q`
Expected: PASS (all).

- [ ] **Step 5: Commit**

```bash
git add lem_machines.py tests/chemstation/test_lem_fetch_shared.py
git commit -m "v9 H: lem_machines shares its bounded fetch (fetch_bytes, fetch_json)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H2: `cs_store` additions and the lane H test helpers

**Files:**
- Modify: `cs_store.py` (inside lane S's `timeline`, `runs` and `verdicts` classes)
- Create: `tests/chemstation/lane_h_helpers.py`
- Test: `tests/chemstation/test_cs_store_additions.py`

- [ ] **Step 1: Write the helpers** (`tests/chemstation/lane_h_helpers.py`)

```python
"""Lane H test helpers (not a conftest: see tests/pipeline/pipeline_helpers.py
for why). ``cshub`` is a hub data folder with gc1, gc2 (GC-2, on LEM machine
UID2) and gc3 (disabled), a token for each, and GC_DATA_DIR pointing at it.
``CsHub.ready()`` makes every control item (1, 2, 3, 5, 8) pass for real and
turns the hub switch on: it is also what an end-to-end test must seed."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent.parent
for _p in (TESTS.parent, TESTS, TESTS / "pipeline", TESTS / "golden", TESTS / "chemstation"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from pipeline_helpers import Hub  # noqa: E402

import admin_auth  # noqa: E402
import cs_settings  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402
import instruments  # noqa: E402
import store  # noqa: E402

UID2 = "3afa991a66e9"
METHOD = "SIMDISTB.M"
PW = "lane-h-admin-pw"
FIXTURE = TESTS / "fixtures" / "chemstation" / "lem_machines_2026-12-01.json"
OK_BLOCK = {"bridge": "ok", "service": "GC2", "cp_status": "READY", "acq_status": "STANDBY",
            "acq_status_since": "2026-12-01T09:00:00", "method_on": 0, "sequence_on": 0,
            "method": METHOD, "data_file": None, "sample": None, "inst_name": "GC-2",
            "control_enabled": True, "run": None, "abort_supported": False,
            "vial_supported": False, "polled_at": "2026-12-01T09:00:05"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def lem_payload() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def machine(uid: str = UID2) -> dict:
    return next(m for m in lem_payload()["machines"] if m["machine_uid"] == uid)


def target_tests(uid: str = UID2) -> list:
    return [t["test"] for t in machine(uid)["qc_targets"]]


def qc_row(uid: str = UID2, *, fail: str | None = None, missing: str | None = None) -> dict:
    """An AF26 result row inside LEM's limits (each cut's middle, in the
    'corrected' form: raw = middle - correction). ``fail`` names a test ending
    ("90% Recovery") read 5 below its low; ``missing`` one left empty."""
    row = {"Lab ID": "AF26"}
    for spec in machine(uid)["effective_specs"]:
        col = cs_settings.default_qc_column(spec["test_name"])
        end = spec["test_name"].rsplit(",", 1)[-1].strip()
        value = (spec["low"] + spec["high"]) / 2 - spec["correction"]
        if end == fail:
            value = spec["low"] - 5 - spec["correction"]
        row[col] = "" if end == missing else round(value, 2)
    return row


def timeline_event(seq: int, kind: str, *, at: str = "2026-12-01 08:00:00", frm=None, to=None) -> dict:
    """One cs_timeline row in both spellings (Contract note 3)."""
    return {"agent_seq": seq, "seq": seq, "at": at, "kind": kind, "from_state": frm, "from": frm,
            "to_state": to, "to": to, "method": METHOD, "data_file": None, "detail": None}


def make_sequence(db, rows, *, iid: str = "gc2", state: str = "running", first_ask: bool = True):
    """``(sequence id, [run ids])``: a sequence of ``rows`` (``name``, ``kind``
    and any run column) in ``state``, made through cs_store."""
    now = store.now_iso()
    seq_id = cs_store.sequences.create(iid, state=state, by="test", method=METHOD, at=now, db=db)
    base = {"vial": None, "vial_pinned": 0, "method": None, "batch_id": None,
            "added_in_qc_only": 0, "note": None}
    ids = cs_store.runs.insert(seq_id, [dict(base, **r) for r in rows], at_position=1, db=db)
    if state != "draft":
        cs_store.sequences.update(seq_id, state=state, started_at=now,
                                  first_ask_at=now if first_ask else None, db=db)
    return seq_id, ids


class CsHub:
    def __init__(self, root: Path):
        self.hub = Hub(root)
        self.db = self.hub.db
        self.data = self.hub.data
        self.hub.gc1()
        self.hub.gc2(lem_machine_uid=UID2)
        store.instruments.upsert({"id": "gc3", "name": "GC-3", "enabled": 0,
                                  "method_map": json.dumps(instruments.DEFAULT_METHOD_MAP),
                                  "live_since": datetime(2020, 1, 1)}, db=self.db)
        self.tokens = {i: ingest_api.mint_token(i, db=self.db) for i in ("gc1", "gc2", "gc3")}
        self._n = 0

    def save_settings(self, iid: str = "gc2", **over) -> dict:
        raw = dict({"bridge_enabled": True, "cal_name": "CAL D2887", "default_method": METHOD}, **over)
        clean = cs_settings.clean(raw)
        cs_store.cs_instrument.set_settings(iid, clean, db=self.db)
        return clean

    def heartbeat(self, iid: str = "gc2", *, block=OK_BLOCK, at=None) -> None:
        ingest_api.record_heartbeat(iid, {"version": "v9.0.0", "state": "idle"}, db=self.db,
                                    publish=False)
        if block is not None:
            cs_store.agent_cs.record(iid, dict(block), store._ts(at or utcnow()), db=self.db)

    def seed_limits(self, uid: str = UID2, *, at=None) -> None:
        import qc_check
        store.settings_kv.set(qc_check.LIMITS_KEY.format(uid=uid), json.dumps(
            {"machine": machine(uid), "fetched_at": store._ts(at or utcnow())}), db=self.db)

    def seed_pairing(self, iid: str = "gc2", uid: str = UID2) -> None:
        import qc_check
        rec = {t: {"at": store.now_iso(), "form": "corrected",
                   "column": cs_settings.default_qc_column(t)} for t in target_tests(uid)}
        store.settings_kv.set(qc_check.PAIRING_KEY.format(iid=iid), json.dumps(rec), db=self.db)

    def ready(self, iid: str = "gc2") -> None:
        self.save_settings(iid)
        self.heartbeat(iid)
        cs_store.inventory.replace(iid, [METHOD], seen_at=store.now_iso(), db=self.db)
        cs_store.timeline.add_many(iid, [                   # one run start and end (lane S note 6)
            timeline_event(1, "pre-run", frm="STANDBY", to="PRERUN"),
            timeline_event(2, "state", frm="PRERUN", to="RUN"),
            timeline_event(3, "state", frm="RUN", to="POSTRUN"),
            timeline_event(4, "post-run", frm="RUN", to="POSTRUN"),
            timeline_event(5, "state", frm="POSTRUN", to="STANDBY")],
            received_at=store.now_iso(), db=self.db)
        self.seed_limits()
        self.seed_pairing(iid)
        cs_store.cs_instrument.set_control(iid, True, db=self.db)

    def final_sample(self, iid: str, lab_id: str, injection_dt: str, results=None, *,
                     is_blank: int = 0) -> int:
        self._n += 1
        with store.connection(self.db) as conn:
            with store.write_txn(conn):
                sid = store.samples.insert_received(
                    iid, lab_id, injection_dt, "cdf", cdf_sha256=f"{self._n:064x}",
                    cdf_path=f"cdf/{iid}/s{self._n}.CDF", method_name=METHOD,
                    is_blank=is_blank, db=conn)
                store.add_revision(conn, sid, results or {"Lab ID": lab_id}, reason="processed")
                store.samples.set_status(sid, "final", db=conn)
        return sid


def set_admin_password(db, monkeypatch) -> str:
    monkeypatch.setattr(admin_auth, "ITERATIONS", 1000)        # speed only
    store.settings_kv.set(admin_auth.KEY, admin_auth._encode(PW), db=db)
    admin_auth.reset_throttle()
    return PW


@pytest.fixture()
def cshub(tmp_path, monkeypatch):
    import distill
    distill._CAL_CACHE.clear()
    h = CsHub(tmp_path)
    monkeypatch.setenv("GC_DATA_DIR", str(h.data))
    for name, reset in (("qc_check", "reset_cache"), ("cs_status", "reset_live"),
                        ("labvision", "reset_cache")):
        mod = sys.modules.get(name)
        if mod is not None and hasattr(mod, reset):
            getattr(mod, reset)()
    yield h
    distill._CAL_CACHE.clear()
```

- [ ] **Step 2: Write the failing test** (`tests/chemstation/test_cs_store_additions.py`)

```python
"""Contract note 2: the three reads lane H adds to cs_store."""
from __future__ import annotations

from lane_h_helpers import cshub, make_sequence, timeline_event  # noqa: F401

import cs_store
import store


def test_timeline_max_seq(cshub):
    assert cs_store.timeline.max_seq("gc2", db=cshub.db) == -1
    cs_store.timeline.add_many("gc2", [timeline_event(3, "state"), timeline_event(7, "pre-run")],
                               received_at=store.now_iso(), db=cshub.db)
    assert cs_store.timeline.max_seq("gc2", db=cshub.db) == 7
    assert cs_store.timeline.max_seq("gc1", db=cshub.db) == -1


def test_runs_by_sample(cshub):
    sid = cshub.final_sample("gc2", "26-1183", "2026-12-01 10:00:00")
    _seq, (_blank, run) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"},
                                                   {"name": "26-1183", "kind": "sample"}])
    assert cs_store.runs.by_sample(sid, db=cshub.db) is None
    cs_store.runs.update(run, sample_id=sid, db=cshub.db)
    assert cs_store.runs.by_sample(sid, db=cshub.db)["id"] == run


def test_verdicts_list_for_newest_first(cshub):
    a = cshub.final_sample("gc2", "AF26", "2026-12-01 08:00:00")
    b = cshub.final_sample("gc2", "AF26", "2026-12-01 09:00:00")
    for sid, dt in ((a, "2026-12-01 08:00:00"), (b, "2026-12-01 09:00:00")):
        cs_store.verdicts.add(sample_id=sid, revision=1, instrument_id="gc2", run_id=None,
                              qc_name="AF26", injection_dt=dt, at=store.now_iso(), outcome="pass",
                              reason="ok", cuts=[{"test": "IBP", "ok": True}],
                              limits={"source": "lem"}, first=True, db=cshub.db)
    rows = cs_store.verdicts.list_for("gc2", db=cshub.db)
    assert [r["sample_id"] for r in rows] == [b, a]
    assert rows[0]["cuts"] == [{"test": "IBP", "ok": True}]
    assert rows[0]["limits"] == {"source": "lem"}
    assert cs_store.verdicts.list_for("gc1", db=cshub.db) == []
```

- [ ] **Step 3: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store_additions.py -q`
Expected: FAIL with `AttributeError: ... has no attribute 'max_seq'` (or `by_sample` / `list_for`). If lane S shipped one already, its test passes; add only the missing ones (`grep -n "def max_seq\|def by_sample\|def list_for" cs_store.py`).

- [ ] **Step 4: Implement** (in `cs_store.py`; it already imports `json` and `store`, add them at the top if not)

Inside `class timeline:` add:

```python
    @staticmethod
    def max_seq(iid, *, db=None) -> int:
        """The highest agent_seq stored for this instrument, -1 when none
        (lane H: only events newer than this pause or alert)."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT MAX(agent_seq) FROM cs_timeline WHERE instrument_id=?",
                             (iid,)).fetchone()
        return -1 if r is None or r[0] is None else int(r[0])
```

Inside `class runs:` add:

```python
    @staticmethod
    def by_sample(sample_id, *, db=None):
        """The run this sample is linked to (newest if two), or None."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT * FROM sequence_runs WHERE sample_id=? ORDER BY id DESC "
                             "LIMIT 1", (sample_id,)).fetchone()
        return None if r is None else dict(r)
```

Inside `class verdicts:` add:

```python
    @staticmethod
    def list_for(iid, *, limit: int = 20, db=None) -> list:
        """This GC's verdicts, newest injection first, JSON columns decoded."""
        limit = max(1, min(int(limit), 500))
        with store.connection(db) as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM qc_verdicts WHERE instrument_id=? "
                "ORDER BY injection_dt DESC, id DESC LIMIT ?", (iid, limit))]
        for r in rows:
            for key in ("cuts", "limits"):
                if isinstance(r.get(key), str):
                    try:
                        r[key] = json.loads(r[key])
                    except ValueError:
                        r[key] = None
        return rows
```

- [ ] **Step 5: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store_additions.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add cs_store.py tests/chemstation/lane_h_helpers.py tests/chemstation/test_cs_store_additions.py
git commit -m "v9 H: cs_store reads lane H needs (max_seq, by_sample, verdicts.list_for); test helpers

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H3: `cs_status`: the block, the heartbeat answer, live summary, errors, alert choke point

**Files:**
- Create: `cs_status.py`
- Modify: `ingest_api.py` (`api_agent_heartbeat`)
- Test: `tests/chemstation/test_cs_status.py`

- [ ] **Step 1: Write the failing test**

```python
"""Contract §5 heartbeat: the chemstation block is cleaned and stored, and the
answer carries cs_config and cs_sequence. Plus the live summary, status, the
time helpers and cs_status.alert (never raises)."""
from __future__ import annotations

import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

flask = pytest.importorskip("flask")

import cs_status  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402


def test_clean_block_keeps_known_fields_only():
    raw = dict(OK_BLOCK, extra="dropped", sample="x" * 300, method_on=True,
               run={"id": 417, "state": "running", "evil": 1})
    out = cs_status.clean_block(raw)
    assert "extra" not in out
    assert out["sample"] == "x" * 200
    assert out["method_on"] is None                       # a bool is not an int here
    assert out["run"] == {"id": 417, "state": "running"}
    assert out["bridge"] == "ok" and out["control_enabled"] is True


@pytest.mark.parametrize("raw", [{"bridge": "weird"}, "ok", ["ok"], {"service": "x"}])
def test_a_bad_block_is_stored_as_dde_error(raw):
    assert cs_status.clean_block(raw) == {"bridge": "dde-error", "detail": "bad block"}


def test_no_block_is_none():
    assert cs_status.clean_block(None) is None


def test_bad_run_is_dropped():
    assert cs_status.clean_block(dict(OK_BLOCK, run={"id": "417", "state": "running"}))["run"] is None
    assert cs_status.clean_block(dict(OK_BLOCK, run={"id": 1, "state": "ended"}))["run"] is None


def test_time_helpers():
    assert cs_status.local_text("2026-12-01T09:58:27") == "2026-12-01 09:58:27"
    assert cs_status.local_text("2026-12-01T09:58:27Z") is None
    assert cs_status.local_text("nonsense") is None
    aware = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
    assert cs_status.parse_iso(cs_status.iso(aware)) == aware
    assert cs_status.to_local(aware) == aware.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    back = cs_status.agent_local_to_utc(cs_status.to_local(aware))
    assert back == aware


def test_record_block_status_and_live(cshub):
    now = utcnow()
    cs_status.record_block("gc2", cs_status.clean_block(OK_BLOCK), db=cshub.db, now=now)
    block, seen = cs_store.agent_cs.get("gc2", db=cshub.db)
    assert block["bridge"] == "ok" and seen
    st = cs_status.status("gc2", db=cshub.db, now=now + timedelta(seconds=30))
    assert st["live"] is True and st["age_s"] == 30 and st["state"] == "STANDBY"
    assert st["since"] == "2026-12-01 09:00:00"
    assert cs_status.live_summary()["gc2"]["state"] == "STANDBY"
    late = cs_status.status("gc2", db=cshub.db, now=now + timedelta(seconds=200))
    assert late["live"] is False


def test_record_block_none_changes_nothing(cshub):
    cs_status.record_block("gc2", None, db=cshub.db)
    assert cs_store.agent_cs.get("gc2", db=cshub.db) == (None, None)


def test_heartbeat_answer(cshub):
    assert cs_status.heartbeat_answer("gc2", db=cshub.db) == {"cs_config": None, "cs_sequence": None}
    cshub.save_settings("gc2", cs_instrument=2, dde_service="GC 2 Online", stuck_minutes=15)
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"}])
    assert cs_status.heartbeat_answer("gc2", db=cshub.db) == {
        "cs_config": {"enabled": True, "instrument": 2, "dde_service": "GC 2 Online",
                      "stuck_minutes": 15},
        "cs_sequence": {"id": seq_id}}


def test_cs_name(cshub):
    assert cs_status.cs_name(cs_store.cs_instrument.get("gc2", db=cshub.db)) == "GC-2"
    cshub.save_settings("gc2", cs_inst_name="Instrument 2")
    assert cs_status.cs_name(cs_store.cs_instrument.get("gc2", db=cshub.db)) == "Instrument 2"


def test_a_disabled_instrument_is_named_no_sequence(cshub):
    make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"}], iid="gc3")
    assert cs_status.heartbeat_answer("gc3", db=cshub.db)["cs_sequence"] is None


def test_alert_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("outbox down")
    monkeypatch.setitem(sys.modules, "alerts", types.SimpleNamespace(enqueue=boom))
    assert cs_status.alert("gc2", "qc-late", {"instrument": "GC-2"}) is None
    seen = []
    monkeypatch.setitem(sys.modules, "alerts", types.SimpleNamespace(
        enqueue=lambda *a, **k: seen.append((a, k)) or 7))
    assert cs_status.alert("gc2", "qc-late", {"instrument": "GC-2"}, dedupe_key="k") == 7
    assert seen[0][0] == ("gc2", "qc-late", {"instrument": "GC-2"})
    assert seen[0][1]["dedupe_key"] == "k"


def test_refused_carries_reason():
    exc = cs_status.Refused("busy", "Another sequence is running.")
    assert exc.reason == "busy" and exc.message == "Another sequence is running."
    assert issubclass(cs_status.NotFound, LookupError)
    assert issubclass(cs_status.BadRequest, ValueError)


# ── the heartbeat route (bare Flask, ingest_api's Blueprint) ────────────────

@pytest.fixture()
def client(cshub, monkeypatch):
    monkeypatch.setattr(ingest_api, "agent_package", lambda version=None: (b"", "0" * 64))
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    return app.test_client()


def _hb(client, token, **extra):
    body = {"version": "v9.0.0", "state": "idle"}
    body.update(extra)
    return client.post("/api/agent/heartbeat", json=body,
                       headers={"Authorization": f"Bearer {token}"})


def test_heartbeat_without_a_block(client, cshub):
    r = _hb(client, cshub.tokens["gc2"])
    assert r.status_code == 200
    body = r.get_json()
    assert body["cs_config"] is None and body["cs_sequence"] is None
    assert "command" in body and "server_time" in body
    assert cs_store.agent_cs.get("gc2", db=cshub.db) == (None, None)


def test_heartbeat_stores_the_block_and_answers(client, cshub):
    cshub.save_settings("gc2")
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"}])
    r = _hb(client, cshub.tokens["gc2"], chemstation=OK_BLOCK)
    assert r.status_code == 200
    assert r.get_json()["cs_config"] == {"enabled": True, "instrument": 1, "dde_service": None,
                                         "stuck_minutes": 10}
    assert r.get_json()["cs_sequence"] == {"id": seq_id}
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0]["acq_status"] == "STANDBY"


def test_heartbeat_with_a_bad_block_still_answers(client, cshub):
    r = _hb(client, cshub.tokens["gc2"], chemstation={"bridge": "on fire"})
    assert r.status_code == 200
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0] == {"bridge": "dde-error",
                                                            "detail": "bad block"}


def test_a_disabled_bridge_block_is_stored(client, cshub):
    r = _hb(client, cshub.tokens["gc2"], chemstation={"bridge": "disabled"})
    assert r.status_code == 200
    block = cs_store.agent_cs.get("gc2", db=cshub.db)[0]
    assert block["bridge"] == "disabled" and block["acq_status"] is None
    assert cs_status.status("gc2", db=cshub.db)["state"] == "disabled"


def test_heartbeat_survives_a_broken_status_module(client, cshub, monkeypatch):
    monkeypatch.setattr(cs_status, "heartbeat_answer", lambda *a, **k: 1 / 0)
    r = _hb(client, cshub.tokens["gc2"], chemstation=OK_BLOCK)
    assert r.status_code == 200
    assert r.get_json()["cs_sequence"] is None
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_status.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'cs_status'`.

- [ ] **Step 3: Write `cs_status.py`**

```python
"""cs_status.py: the hub's view of each GC's ChemStation (v9; spec §4, §8, §15;
contract §5, §6).

* ``clean_block`` validates the heartbeat's ``chemstation`` block: unknown
  keys dropped, strings capped at 200, a bad ``bridge`` stores the whole block
  as ``{"bridge": "dde-error", "detail": "bad block"}``.
* ``record_block`` stores it (``cs_store.agent_cs``) and refreshes the live
  summary; ``heartbeat_answer`` is what the heartbeat adds (``cs_config``,
  ``cs_sequence``); ``status`` is ``GET /api/instruments/<id>/chemstation``.
* ``add_events`` / ``set_inventory`` (the agent's timeline and method list)
  and ``link_sample`` (a sample ↔ its run, inside ``pipeline.submit``'s
  transaction) are added by later tasks.
* ``live_summary`` is ``/api/live``'s ``chemstation`` (memory only), filled by
  ``note_live`` on each heartbeat, event and decision, and by the ticker.
* ``alert`` is lane H's one way to queue an alert: after the commit, never
  raising (contract §6 locking rule).
* ``Refused`` / ``NotFound`` / ``BadRequest``: the three refusals every lane H
  module raises (409 / 404 / 400); ``sequences.Refused`` is this class.
* Time helpers. Store stamps are aware UTC ISO strings (``iso``); agent and
  injection times are naive hub-local ``YYYY-MM-DD HH:MM:SS``
  (``local_text``, ``to_local``), as ``samples.injection_dt`` is stored.
"""
from __future__ import annotations

import copy
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Optional

import admin_auth
import cs_settings
import cs_store
import live
import store

log = logging.getLogger("cs_status")

BRIDGE_STATES = ("ok", "disabled", "no-chemstation", "dde-error", "cp-busy-stuck")
BAD_BLOCK = {"bridge": "dde-error", "detail": "bad block"}
TEXT_MAX = 200
_STR_KEYS = ("service", "cp_status", "acq_status", "acq_status_since", "method", "data_file",
             "sample", "inst_name", "polled_at")
_INT_KEYS = ("method_on", "sequence_on")
_BOOL_KEYS = ("control_enabled", "abort_supported", "vial_supported")
_RUN_STATES = ("starting", "running")
LIVE_KEYS = ("state", "since", "sequence_id", "gate_reason", "eta", "qc_only")


# ── refusals ────────────────────────────────────────────────────────────────

class Refused(Exception):
    """A refusal the person can act on: 409 ``{"error": message, "reason": reason}``."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


class NotFound(LookupError):
    """An unknown instrument, sequence, run or request: 404."""


class BadRequest(ValueError):
    """A malformed argument: 400."""


# ── time ────────────────────────────────────────────────────────────────────

def utc_now(now: Optional[datetime] = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """An aware datetime as the store's canonical UTC stamp."""
    return store._ts(dt)


def parse_iso(text: Any) -> Optional[datetime]:
    """A store stamp (aware) as a datetime; None when absent or unreadable."""
    if not isinstance(text, str) or not text:
        return None
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def local_text(value: Any) -> Optional[str]:
    """A naive local time (the agent's ``YYYY-MM-DDTHH:MM:SS``, or the space
    form) as ``samples.injection_dt``'s ``YYYY-MM-DD HH:MM:SS``; None if it is
    not one (an offset or ``Z`` is refused: agent times are local)."""
    if not isinstance(value, str) or not value or len(value) > 40:
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is not None:
        return None
    return store.local_dt(dt.replace(microsecond=0))


def to_local(value: Any) -> Optional[str]:
    """A store stamp (or aware datetime) as hub-local ``YYYY-MM-DD HH:MM:SS``."""
    dt = value if isinstance(value, datetime) else parse_iso(value)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return store.local_dt(dt.astimezone().replace(tzinfo=None, microsecond=0))


def agent_local_to_utc(value: Any) -> Optional[datetime]:
    """An agent's naive local time as an aware UTC datetime (the agent and the
    hub keep local time on the same lab clock; skew is shown on /api/agents)."""
    text = local_text(value)
    if text is None:
        return None
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _db(db):
    return db if db is not None else admin_auth.hub_db()


# ── the block ───────────────────────────────────────────────────────────────

def clean_block(raw: Any) -> Optional[dict]:
    """The heartbeat's ``chemstation`` block, cleaned (contract §5)."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("bridge") not in BRIDGE_STATES:
        return dict(BAD_BLOCK)
    out: dict = {"bridge": raw["bridge"]}
    for k in _STR_KEYS:
        v = raw.get(k)
        out[k] = v[:TEXT_MAX] if isinstance(v, str) else None
    for k in _INT_KEYS:
        v = raw.get(k)
        out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 9 else None
    for k in _BOOL_KEYS:
        v = raw.get(k)
        out[k] = v if isinstance(v, bool) else None
    run = raw.get("run")
    out["run"] = None
    if (isinstance(run, dict) and isinstance(run.get("id"), int)
            and not isinstance(run.get("id"), bool) and run.get("state") in _RUN_STATES):
        out["run"] = {"id": run["id"], "state": run["state"]}
    return out


def cs_name(inst: dict) -> str:
    """ChemStation's own name for the GC (``cs_settings.cs_inst_name``), else
    the hub's display name: what a go sends as ``instrument_name`` and what run
    setup item 2 compares with ``_InstName$`` (Contract note 10)."""
    return (inst.get("settings") or {}).get("cs_inst_name") or inst.get("name") or inst["id"]


def _state_of(block: Optional[dict]) -> Optional[str]:
    if not block:
        return None
    if block.get("bridge") == "ok" and block.get("acq_status"):
        return block["acq_status"]
    return block.get("bridge")


def record_block(iid: str, block: Optional[dict], *, db=None, now=None) -> None:
    """Store a cleaned block (``None``: nothing to store) and publish it live."""
    if block is None:
        return
    now = utc_now(now)
    cs_store.agent_cs.record(iid, block, iso(now), db=_db(db))
    note_live(iid, state=_state_of(block), since=local_text(block.get("acq_status_since")))
    live.publish("instrument", {"instrument_id": iid})


def status(iid: str, *, db=None, now=None) -> dict:
    """``GET /api/instruments/<id>/chemstation``: the block, its age, whether it
    is live (seen within ``live.LIVE_SECONDS``) and the time in this state."""
    now = utc_now(now)
    block, seen = cs_store.agent_cs.get(iid, db=_db(db))
    seen_dt = parse_iso(seen)
    age = max(0, int(round((now - seen_dt).total_seconds()))) if seen_dt else None
    since = local_text((block or {}).get("acq_status_since"))
    in_state = None
    if since is not None:
        local_now = now.astimezone().replace(tzinfo=None)
        in_state = max(0, int((local_now - datetime.fromisoformat(since)).total_seconds()))
    return {"instrument_id": iid, "block": block, "seen": seen, "age_s": age,
            "live": age is not None and age <= live.LIVE_SECONDS, "state": _state_of(block),
            "since": since, "time_in_state_s": in_state}


def heartbeat_answer(iid: str, *, db=None) -> dict:
    """``{"cs_config", "cs_sequence"}`` for the heartbeat's answer (contract §5):
    ``cs_config`` is None until the run setup settings were saved once (the raw
    column, Contract note 4); ``cs_sequence`` names the active sequence, never
    for a disabled instrument."""
    db = _db(db)
    row = store.instruments.get(iid, db=db)
    if row is None:
        return {"cs_config": None, "cs_sequence": None}
    cfg = None
    if row.get("cs_settings"):
        s = cs_settings.from_row(row["cs_settings"])
        cfg = {"enabled": bool(s["bridge_enabled"]), "instrument": s["cs_instrument"],
               "dde_service": s["dde_service"], "stuck_minutes": s["stuck_minutes"]}
    seq = cs_store.sequences.active_for(iid, db=db) if row.get("enabled", 1) else None
    return {"cs_config": cfg, "cs_sequence": {"id": seq["id"]} if seq else None}


# ── live (memory only) ──────────────────────────────────────────────────────

_live_lock = threading.Lock()
_LIVE: dict = {}


def note_live(iid: str, **fields) -> None:
    """Merge ``fields`` (``LIVE_KEYS``) into the instrument's live summary."""
    try:
        with _live_lock:
            cur = _LIVE.setdefault(iid, dict.fromkeys(LIVE_KEYS))
            for k, v in fields.items():
                if k in LIVE_KEYS:
                    cur[k] = copy.deepcopy(v)
    except Exception:  # noqa: BLE001 - live is never worth failing a caller
        log.exception("cs_status: live note for %s failed", iid)


def live_summary(*, db=None, now=None) -> dict:
    """``{iid: {state, since, sequence_id, gate_reason, eta, qc_only}}`` from
    memory (``/api/live`` never reads SQLite)."""
    with _live_lock:
        return copy.deepcopy(_LIVE)


def reset_live() -> None:
    """Tests only."""
    with _live_lock:
        _LIVE.clear()


# ── alerts ──────────────────────────────────────────────────────────────────

def alert(iid: Optional[str], event: str, facts: dict, *, dedupe_key: Optional[str] = None,
          db=None, now=None) -> Optional[int]:
    """Queue an alert (``alerts.enqueue``) after a commit. Logs and returns None
    on any failure; never raises (contract §6)."""
    try:
        import alerts
        facts = {k: v for k, v in (facts or {}).items() if v is not None}
        return alerts.enqueue(iid, event, facts, dedupe_key=dedupe_key, db=db, now=now)
    except Exception:  # noqa: BLE001
        log.exception("cs_status: alert %s for %s could not be queued", event, iid)
        return None
```

- [ ] **Step 4: Wire the heartbeat** (`ingest_api.py`, function `api_agent_heartbeat`)

Replace:

```python
    try:
        values = _heartbeat_values(json.loads(raw or b"null"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        return _err(f"bad heartbeat: {str(exc)[:200]}", 400)
    command = record_heartbeat(inst["id"], values, take_command=bool(inst.get("enabled", 1)))
```

with:

```python
    try:
        body = json.loads(raw or b"null")
        values = _heartbeat_values(body)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        return _err(f"bad heartbeat: {str(exc)[:200]}", 400)
    command = record_heartbeat(inst["id"], values, take_command=bool(inst.get("enabled", 1)))
    if "chemstation" in body:
        _record_chemstation(inst["id"], body.get("chemstation"))
```

and replace:

```python
    return jsonify({"command": command, "agent_package_sha256": pkg_sha,
                    "server_time": now.strftime(_AGENT_TIME)})
```

with:

```python
    answer = {"command": command, "agent_package_sha256": pkg_sha,
              "server_time": now.strftime(_AGENT_TIME)}
    answer.update(_chemstation_answer(inst["id"]))
    return jsonify(answer)


def _record_chemstation(instrument_id: str, raw) -> None:
    """v9: store the heartbeat's chemstation block (never breaks a heartbeat)."""
    try:
        import cs_status
        cs_status.record_block(instrument_id, cs_status.clean_block(raw))
    except Exception:  # noqa: BLE001
        log.exception("heartbeat: the chemstation block of %s was not recorded", instrument_id)


def _chemstation_answer(instrument_id: str) -> dict:
    """v9: ``cs_config`` and ``cs_sequence`` (both None if they can't be read:
    the agent then starts nothing)."""
    try:
        import cs_status
        return cs_status.heartbeat_answer(instrument_id)
    except Exception:  # noqa: BLE001
        log.exception("heartbeat: the chemstation answer for %s failed", instrument_id)
        return {"cs_config": None, "cs_sequence": None}
```

- [ ] **Step 5: Run it to pass, plus the existing heartbeat tests**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_status.py tests/ingest/test_heartbeat_state.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add cs_status.py ingest_api.py tests/chemstation/test_cs_status.py
git commit -m "v9 H: cs_status (block, heartbeat answer, live summary, refusals, alert); heartbeat wiring

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H4: `cs_status.add_events` and `set_inventory` (stored, acked)

**Files:**
- Modify: `cs_status.py`
- Test: `tests/chemstation/test_cs_events.py`

- [ ] **Step 1: Write the failing test**

```python
"""Contract §5 events and inventory: stored, acked, re-sent batches harmless."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub  # noqa: F401

import cs_status
import cs_store


def _ev(seq, kind="state", at="2026-12-01T09:00:00", **kw):
    return dict({"seq": seq, "at": at, "kind": kind, "from": "STANDBY", "to": "PRERUN",
                 "method": "SIMDISTB.M", "data_file": None, "detail": None}, **kw)


def test_events_are_stored_and_acked(cshub):
    acked = cs_status.add_events("gc2", [_ev(1), _ev(2, "pre-run"), _ev(5, "post-run")],
                                 db=cshub.db)
    assert acked == 5
    rows = cs_store.timeline.list_for("gc2", db=cshub.db)
    assert sorted(r["agent_seq"] for r in rows) == [1, 2, 5]
    assert {r["kind"] for r in rows} == {"state", "pre-run", "post-run"}
    assert all(r["at"] == "2026-12-01 09:00:00" for r in rows)


def test_a_resent_batch_is_acked_and_not_stored_twice(cshub):
    cs_status.add_events("gc2", [_ev(1), _ev(2)], db=cshub.db)
    assert cs_status.add_events("gc2", [_ev(1), _ev(2)], db=cshub.db) == 2
    assert len(cs_store.timeline.list_for("gc2", db=cshub.db)) == 2


def test_unknown_kinds_and_bad_times_are_acked_not_stored(cshub):
    acked = cs_status.add_events("gc2", [_ev(1, "teleport"), _ev(2, at="2026-12-01T09:00:00Z"),
                                         _ev(3)], db=cshub.db)
    assert acked == 3
    assert [r["agent_seq"] for r in cs_store.timeline.list_for("gc2", db=cshub.db)] == [3]


def test_an_empty_batch_acks_what_is_stored(cshub):
    cs_status.add_events("gc2", [_ev(4)], db=cshub.db)
    assert cs_status.add_events("gc2", [], db=cshub.db) == 4


@pytest.mark.parametrize("events", [
    "nope", [_ev(2), _ev(2)], [_ev(3), _ev(1)], [{"seq": True, "kind": "state"}],
    [{"seq": -1, "kind": "state"}], [_ev(i) for i in range(501)], ["x"]])
def test_bad_batches_are_400(cshub, events):
    with pytest.raises(cs_status.BadRequest):
        cs_status.add_events("gc2", events, db=cshub.db)


def test_long_strings_are_capped(cshub):
    cs_status.add_events("gc2", [_ev(1, detail="d" * 500)], db=cshub.db)
    assert len(cs_store.timeline.list_for("gc2", db=cshub.db)[0]["detail"]) == 200


def test_inventory_keeps_valid_method_names(cshub):
    n = cs_status.set_inventory("gc2", ["SIMDISTB.M", "bad name.M", "SIMDISTB.M", 7, "AF26.M"],
                                db=cshub.db)
    assert n == 2
    assert cs_store.inventory.names("gc2", db=cshub.db) == {"SIMDISTB.M", "AF26.M"}


@pytest.mark.parametrize("names", ["SIMDISTB.M", [f"M{i}.M" for i in range(501)]])
def test_bad_inventory_is_400(cshub, names):
    with pytest.raises(cs_status.BadRequest):
        cs_status.set_inventory("gc2", names, db=cshub.db)
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_events.py -q`
Expected: FAIL with `AttributeError: module 'cs_status' has no attribute 'add_events'`.

- [ ] **Step 3: Implement** — add `import cs_rules` to `cs_status.py`'s imports, and append:

```python
# ── events and inventory (contract §5) ─────────────────────────────────────

EVENT_KINDS = ("state", "pre-run", "post-run", "method-loaded", "cs-closed", "stuck", "error",
               "no-injection", "external-run")
PROBLEM_KINDS = ("stuck", "error", "no-injection", "external-run")
MAX_EVENTS = 500
MAX_METHODS = 500
SEQ_MAX = 2 ** 63


def _timeline_row(ev: dict, seq: int, at: str) -> dict:
    """One cs_timeline row in both spellings (Contract note 3)."""
    def text(key):
        v = ev.get(key)
        return v[:TEXT_MAX] if isinstance(v, str) else None
    frm, to = text("from"), text("to")
    return {"agent_seq": seq, "seq": seq, "at": at, "kind": ev["kind"], "from_state": frm,
            "from": frm, "to_state": to, "to": to, "method": text("method"),
            "data_file": text("data_file"), "detail": text("detail")}


def _clean_events(events: Any) -> tuple:
    """``(rows to store, highest seq in the batch or -1)``; ``BadRequest`` for
    a malformed batch. An unknown kind or an unreadable time is acked but not
    stored (a newer agent keeps draining its outbox)."""
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise BadRequest(f"events must be a list of at most {MAX_EVENTS}")
    rows, last = [], -1
    for i, ev in enumerate(events):
        if not isinstance(ev, dict):
            raise BadRequest(f"event {i + 1} must be an object")
        seq = ev.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq < SEQ_MAX:
            raise BadRequest(f"event {i + 1} needs a whole-number seq")
        if seq <= last:
            raise BadRequest("seq must increase within a batch")
        last = seq
        at = local_text(ev.get("at"))
        if ev.get("kind") in EVENT_KINDS and at is not None:
            rows.append(_timeline_row(ev, seq, at))
    return rows, last


def add_events(iid: str, events: Any, *, db=None, now=None) -> int:
    """Store the agent's events (only those newer than the highest stored)
    and return ``acked_seq`` (an empty batch: the highest stored, 0 when none)."""
    rows, last = _clean_events(events)
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            before = cs_store.timeline.max_seq(iid, db=conn)
            fresh = [r for r in rows if r["agent_seq"] > before]
            if fresh:
                cs_store.timeline.add_many(iid, fresh, received_at=iso(now), db=conn)
    if fresh:
        live.publish("instrument", {"instrument_id": iid})
    return max(last, before, 0)


def set_inventory(iid: str, names: Any, *, db=None, now=None) -> int:
    """Replace the PC's method list with the valid names in ``names``."""
    if not isinstance(names, list) or len(names) > MAX_METHODS:
        raise BadRequest(f"methods must be a list of at most {MAX_METHODS} names")
    kept = list(dict.fromkeys(n for n in names if isinstance(n, str) and cs_rules.valid_method(n)))
    cs_store.inventory.replace(iid, kept, seen_at=iso(utc_now(now)), db=_db(db))
    live.publish("instrument", {"instrument_id": iid})
    return len(kept)
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_events.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cs_status.py tests/chemstation/test_cs_events.py
git commit -m "v9 H: agent events and method inventory stored and acked

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H5: Run ↔ sample link (`X-GC-Run`, the name + time fallback)

**Files:**
- Modify: `cs_status.py` (`link_sample`), `pipeline.py` (`submit`, `_submit`, new `_link_run`), `ingest_api.py` (`api_ingest`, new `_run_header`)
- Test: `tests/chemstation/test_run_link.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §8 / contract §5: X-GC-Run links a sample to its run in submit's
transaction (only a run of the token's instrument, matching the file's stem or
the CDF's Lab ID); without it, by name and injection time (± 2 min)."""
from __future__ import annotations

import hashlib
import urllib.parse
from datetime import datetime, timezone

import pytest

pytest.importorskip("netCDF4")
flask = pytest.importorskip("flask")

from lane_h_helpers import cshub, make_sequence  # noqa: F401,E402

import cs_status  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402
import store  # noqa: E402

INJECTED = datetime(2026, 9, 25, 14, 23, 0)          # the fixture CDF's local time


def _utc(local_naive: datetime) -> str:
    return store._ts(local_naive.astimezone(timezone.utc))


def _run(db, *, iid="gc2", name="26-1183", data_file="GC2_R000001", start=None, end=None):
    _seq, (rid,) = make_sequence(db, [{"name": name, "kind": "sample"}], iid=iid)
    start = start or datetime(2026, 9, 25, 14, 20)
    cs_store.runs.update(rid, state="ended" if end else "running", attempt=1, data_file=data_file,
                         started_at=_utc(start), ended_at=_utc(end) if end else None, db=db)
    return rid


def _linked(db, rid):
    return cs_store.runs.get(rid, db=db)["sample_id"]


def test_header_and_matching_stem_link(cshub):
    rid = _run(cshub.db)
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")
    assert res.outcome == "created" and _linked(cshub.db, rid) == res.sample_id


def test_the_cdf_lab_id_stands_in_for_the_d_folder(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 9, 0), end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf")
    assert _linked(cshub.db, rid) == res.sample_id


def test_the_d_folder_header_links(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf",
                           run_folder="gc2_r000001.D")
    assert _linked(cshub.db, rid) == res.sample_id


def test_another_runs_folder_is_not_enough(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="SIGNAL01.cdf",
                     run_folder="GC2_R000002.D")
    assert _linked(cshub.db, rid) is None


def test_another_instruments_run_is_never_linked(cshub):
    rid = _run(cshub.db, iid="gc1")
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")
    assert _linked(cshub.db, rid) is None


def test_stem_and_name_both_differ_then_no_header_link(cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="OTHER.CDF")
    assert _linked(cshub.db, rid) is None


def test_name_and_time_fallback(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 14, 22), end=datetime(2026, 9, 25, 14, 40))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", source_name="manual.CDF")
    assert _linked(cshub.db, rid) == res.sample_id


def test_name_but_wrong_time_is_not_linked(cshub):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 17, 0), end=datetime(2026, 9, 25, 17, 20))
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    cshub.hub.submit(cdf, instrument="gc2", source_name="manual.CDF")
    assert _linked(cshub.db, rid) is None


def test_a_failed_link_never_loses_the_sample(cshub, monkeypatch):
    rid = _run(cshub.db)
    monkeypatch.setattr(cs_status, "link_sample", lambda *a, **k: 1 / 0)
    cdf = cshub.hub.cdf(name="26-1183", injected=INJECTED)
    res = cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")
    assert res.outcome == "created" and store.samples.get(res.sample_id, db=cshub.db)
    assert _linked(cshub.db, rid) is None


@pytest.fixture()
def client(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    return app.test_client()


def _ingest(client, token, body, filename, run_header=None, folder=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream",
               "X-GC-SHA256": hashlib.sha256(body).hexdigest(), "X-GC-Mtime": "2026-09-25T14:30:00",
               "X-GC-Filename": urllib.parse.quote(filename)}
    if run_header is not None:
        headers["X-GC-Run"] = run_header
    if folder is not None:
        headers["X-GC-Run-Folder"] = folder
    return client.post("/api/ingest", data=body, headers=headers)


def test_ingest_passes_the_header(client, cshub):
    rid = _run(cshub.db)
    body = cshub.hub.cdf(name="26-1183", injected=INJECTED).read_bytes()
    r = _ingest(client, cshub.tokens["gc2"], body, "GC2_R000001.CDF", str(rid))
    assert r.status_code == 201 and _linked(cshub.db, rid) == r.get_json()["sample_id"]


def test_ingest_passes_the_folder_header(client, cshub):
    rid = _run(cshub.db, name="26-9999", start=datetime(2026, 9, 25, 9, 0),
               end=datetime(2026, 9, 25, 9, 30))
    body = cshub.hub.cdf(name="26-1183", injected=INJECTED).read_bytes()
    r = _ingest(client, cshub.tokens["gc2"], body, "SIGNAL01.cdf", str(rid),
                folder=urllib.parse.quote("GC2_R000001.D"))
    assert r.status_code == 201 and _linked(cshub.db, rid) == r.get_json()["sample_id"]


@pytest.mark.parametrize("bad", ["abc", "-1", "1e3", "9" * 30, " "])
def test_a_garbled_header_is_ignored(client, cshub, bad):
    rid = _run(cshub.db, start=datetime(2026, 9, 25, 9, 0), end=datetime(2026, 9, 25, 9, 30))
    body = cshub.hub.cdf(name="26-1183", injected=INJECTED).read_bytes()
    r = _ingest(client, cshub.tokens["gc2"], body, "GC2_R000001.CDF", bad)
    assert r.status_code == 201 and _linked(cshub.db, rid) is None
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_run_link.py -q`
Expected: FAIL with `TypeError: submit() got an unexpected keyword argument 'run_id'`.

- [ ] **Step 3: Implement `cs_status.link_sample`** — add `from datetime import timedelta` and `from pathlib import Path` to `cs_status.py`'s imports, and append:

```python
# ── run ↔ sample (spec §8) ──────────────────────────────────────────────────

LINK_SLACK = timedelta(minutes=2)


def _run_instrument(conn, run: dict) -> Optional[str]:
    seq = cs_store.sequences.get(run["sequence_id"], db=conn)
    return seq["instrument_id"] if seq else None


def _header_run(conn, iid: str, run_id: int, lab_id: str, source_name: Optional[str],
                run_folder: Optional[str]):
    """The X-GC-Run run when it is this instrument's, unlinked, and the file's
    stem is its data file, or the CDF's folder is ``<data file>.D``, or the
    CDF's Lab ID is its name (Contract note 5)."""
    run = cs_store.runs.get(run_id, db=conn)
    if run is None or run.get("sample_id") is not None or not run.get("data_file"):
        return None
    if _run_instrument(conn, run) != iid:
        return None
    data_file = str(run["data_file"]).casefold()
    stem = Path(source_name).stem.casefold() if source_name else ""
    if stem == data_file or (run_folder or "").strip().casefold() == data_file + ".d":
        return run
    if (lab_id or "").strip().casefold() == str(run["name"]).strip().casefold():
        return run
    return None


def _name_time_run(conn, iid: str, lab_id: str, injection_dt: str):
    """The unlinked run of this instrument named ``lab_id`` whose start..end
    (± 2 min) holds the injection time; the latest start wins."""
    try:
        inj = datetime.fromisoformat(injection_dt)
    except (TypeError, ValueError):
        return None
    best, best_start = None, None
    for r in cs_store.runs.link_candidates(iid, lab_id, db=conn):
        start = parse_iso(r.get("started_at"))
        if r.get("sample_id") is not None or start is None:
            continue
        end = parse_iso(r.get("ended_at"))
        lo = start.astimezone().replace(tzinfo=None) - LINK_SLACK
        hi = (end.astimezone().replace(tzinfo=None) if end else datetime.now()) + LINK_SLACK
        if lo <= inj <= hi and (best_start is None or start > best_start):
            best, best_start = r, start
    return best


def link_sample(conn, iid: str, sample_id: int, *, run_id: Optional[int], lab_id: str,
                injection_dt: str, source_name: Optional[str],
                run_folder: Optional[str] = None) -> Optional[int]:
    """Link a just-received sample to its run inside ``pipeline.submit``'s
    transaction (``conn``); the run id, or None (a manual run)."""
    run = (_header_run(conn, iid, run_id, lab_id, source_name, run_folder)
           if run_id is not None else None)
    if run is None:
        run = _name_time_run(conn, iid, lab_id, injection_dt)
    if run is None:
        return None
    cs_store.runs.update(run["id"], sample_id=sample_id, db=conn)
    return run["id"]
```

- [ ] **Step 4: Thread `run_id` and `run_folder` through `pipeline.submit`**

In `pipeline.py`, function `submit`: change its signature line

```python
           notifier: Optional[Notifier] = None, force_backfill: bool = False) -> SubmitResult:
```

(the one under `def submit(`) to

```python
           notifier: Optional[Notifier] = None, force_backfill: bool = False,
           run_id: Optional[int] = None, run_folder: Optional[str] = None) -> SubmitResult:
```

and its call

```python
    res = _submit(instrument_id, cdf, mtime, source_name, conf=conf, data_dir=data_dir, db=db,
                  notifier=notifier, force_backfill=force_backfill)
```

to

```python
    res = _submit(instrument_id, cdf, mtime, source_name, conf=conf, data_dir=data_dir, db=db,
                  notifier=notifier, force_backfill=force_backfill, run_id=run_id,
                  run_folder=run_folder)
```

In `_submit`, change the signature line

```python
            notifier: Optional[Notifier] = None, force_backfill: bool = False) -> SubmitResult:
```

(the one under `def _submit(`) to

```python
            notifier: Optional[Notifier] = None, force_backfill: bool = False,
            run_id: Optional[int] = None, run_folder: Optional[str] = None) -> SubmitResult:
```

and after the line

```python
                store.jobs.enqueue(PROCESS, {"sample_id": sid}, sample_id=sid, db=conn)
```

add

```python
                _link_run(conn, instrument_id, sid, run_id, lab_id, injection_dt, source_name,
                          run_folder)
```

Then add this function just above `def submit(`:

```python
def _link_run(conn, instrument_id: str, sample_id: int, run_id: Optional[int], lab_id: str,
              injection_dt: str, source_name: Optional[str], run_folder: Optional[str]) -> None:
    """v9 (spec §8): link the new sample to the sequence run that made it, in
    submit's transaction. A savepoint: a failed link is logged and never loses
    the sample."""
    try:
        import cs_status
        with store.write_txn(conn):
            cs_status.link_sample(conn, instrument_id, sample_id, run_id=run_id, lab_id=lab_id,
                                  injection_dt=injection_dt, source_name=source_name,
                                  run_folder=run_folder)
    except Exception:  # noqa: BLE001
        log.exception("pipeline: linking sample %s to a sequence run failed", sample_id)
```

- [ ] **Step 5: Read `X-GC-Run` and `X-GC-Run-Folder` in `ingest_api.api_ingest`**

Replace:

```python
        res = pipeline.submit(inst["id"], body, mtime=mtime, source_name=filename,
                              data_dir=paths.data_dir(), db=_db(None), notifier=_notifier())
```

with:

```python
        res = pipeline.submit(inst["id"], body, mtime=mtime, source_name=filename,
                              data_dir=paths.data_dir(), db=_db(None), notifier=_notifier(),
                              run_id=_run_header(request.headers.get("X-GC-Run")),
                              run_folder=_run_folder_header(request.headers.get("X-GC-Run-Folder")))
```

and add above `@bp.route("/api/ingest", methods=["POST"])`:

```python
def _run_header(raw: Optional[str]) -> Optional[int]:
    """``X-GC-Run`` (v9, contract §5): a decimal run id, else None. A garbled
    header is ignored, never a 400 (the file still matters)."""
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw or len(raw) > 18 or not raw.isascii() or not raw.isdigit():
        return None
    return int(raw)


def _run_folder_header(raw: Optional[str]) -> Optional[str]:
    """``X-GC-Run-Folder`` (v9, lane A): the CDF's parent ``<data file>.D``
    folder, URL-quoted; its last path part without control characters, or None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    name = urllib.parse.unquote(raw.strip(), errors="replace")
    name = _CONTROL.sub("", re.split(r"[\\/]", name)[-1]).strip()
    return name[:64] or None
```

- [ ] **Step 6: Run it to pass, plus the ingest and pipeline suites**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_run_link.py tests/pipeline tests/ingest -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add cs_status.py pipeline.py ingest_api.py tests/chemstation/test_run_link.py
git commit -m "v9 H: X-GC-Run (and X-GC-Run-Folder) link a sample to its run in submit's transaction; name+time fallback

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H6: `cs_control`: issue, long-poll, report, expiry

**Files:**
- Create: `cs_control.py`
- Test: `tests/chemstation/test_cs_control.py`

- [ ] **Step 1: Write the failing test**

```python
"""Contract §5 control: issue, the long-poll (a Condition per GC), reports,
2-minute expiry, abort superseding undelivered requests, cancelled → 409."""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: F401

import cs_control
import cs_status
import cs_store

PUBLIC = ("id", "op", "args", "issued_by", "issued_at", "expires_at")


def test_issue_validates(cshub):
    for op, args in (("run-sequence", {}), ("load-method", {"method": "bad name.M"}),
                     ("load-method", {}), ("wake", {"x": 1}), ("abort", "now")):
        with pytest.raises(cs_status.BadRequest):
            cs_control.issue("gc2", op, args, by="t", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        cs_control.issue("nope", "wake", {}, by="t", db=cshub.db)
    req = cs_control.issue("gc2", "load-method", {"method": "SIMDISTB.M"}, by="Ryan (10.0.0.5)",
                           db=cshub.db)
    assert req["id"].startswith("csr_") and req["state"] == "pending"
    assert req["args"] == {"method": "SIMDISTB.M"} and req["issued_by"] == "Ryan (10.0.0.5)"


def test_wait_returns_a_pending_request_once(cshub):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    got = cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    assert got == {k: req[k] for k in PUBLIC}
    assert cs_store.requests.get(req["id"], db=cshub.db)["state"] == "delivered"
    t0 = time.monotonic()
    assert cs_control.wait_for("gc2", wait_s=0.3, db=cshub.db) is None
    assert 0.25 <= time.monotonic() - t0 < 2.0


def test_another_gcs_request_is_never_delivered(cshub):
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.wait_for("gc1", wait_s=0.1, db=cshub.db) is None


def test_a_request_issued_mid_wait_comes_back_at_once(cshub):
    box = {}

    def waiter():
        t0 = time.monotonic()
        box["req"] = cs_control.wait_for("gc2", wait_s=10, db=cshub.db)
        box["took"] = time.monotonic() - t0

    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.3)
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    t.join(5)
    assert box["req"]["id"] == req["id"] and box["took"] < 2.0


def test_abort_supersedes_undelivered_requests(cshub):
    a = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    b = cs_control.issue("gc2", "load-method", {"method": "SIMDISTB.M"}, by="t", db=cshub.db)
    c = cs_control.issue("gc2", "abort", {}, by="t", db=cshub.db)
    assert [cs_store.requests.get(x["id"], db=cshub.db)["state"] for x in (a, b, c)] == \
        ["cancelled", "cancelled", "pending"]
    assert cs_control.wait_for("gc2", wait_s=1, db=cshub.db)["id"] == c["id"]
    code, body = cs_control.report("gc2", a["id"], {"state": "accepted"}, db=cshub.db)
    assert code == 409 and body["state"] == "cancelled"


def test_a_request_expires_after_two_minutes(cshub):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db,
                           now=utcnow() - timedelta(minutes=3))
    assert cs_control.wait_for("gc2", wait_s=0.1, db=cshub.db) is None
    code, body = cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    assert code == 409 and body["state"] == "expired"


def test_expire_due_counts_once(cshub):
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db, now=utcnow() - timedelta(minutes=5))
    assert cs_control.expire_due(db=cshub.db) == 1
    assert cs_control.expire_due(db=cshub.db) == 0


def test_report_flow_and_repeats(cshub):
    req = cs_control.issue("gc2", "load-method", {"method": "SIMDISTB.M"}, by="t", db=cshub.db)
    cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db) == (200, {"ok": True})
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db) == (200, {"ok": True})
    code, _ = cs_control.report("gc2", req["id"], {"state": "done", "detail": "loaded",
                                                   "status_after": OK_BLOCK}, db=cshub.db)
    assert code == 200
    row = cs_store.requests.get(req["id"], db=cshub.db)
    assert row["state"] == "done" and row["accepted_at"] and row["finished_at"]
    assert row["status_after"]["bridge"] == "ok" and row["detail"] == "loaded"
    code, body = cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    assert code == 409 and body["state"] == "done"


def test_unknown_or_foreign_request_is_404(cshub):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.report("gc1", req["id"], {"state": "accepted"}, db=cshub.db)[0] == 404
    assert cs_control.report("gc2", "csr_nope", {"state": "accepted"}, db=cshub.db)[0] == 404


@pytest.mark.parametrize("body", [{"state": "maybe"}, {}, "accepted", {"state": None}])
def test_a_bad_report_is_400(cshub, body):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.report("gc2", req["id"], body, db=cshub.db)[0] == 400
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_control.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'cs_control'`.

- [ ] **Step 3: Write `cs_control.py`**

```python
"""cs_control.py: control requests for a GC's agent (v9; spec §15, contract §5, §6).

``issue`` records a request (``wake``, ``load-method``, ``abort``) and wakes
that GC's long-poll; an ``abort`` cancels every undelivered request first.
``wait_for`` is the agent's ``GET /control?wait=`` (at most 25 s, a
``threading.Condition`` per instrument, so a request issued mid-wait comes
back at once). ``report`` takes the agent's outcome; a cancelled or expired
request answers 409 ("do not run it"). A request not accepted within 2 minutes
expires (``expire_due``, called by the ticker, and at report time)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from typing import Any, Callable, Optional

import admin_auth
import cs_rules
import cs_status
import cs_store
import live
import store
from cs_status import BadRequest, NotFound, iso, parse_iso, utc_now

log = logging.getLogger("cs_control")

EXPIRES_AFTER = timedelta(minutes=2)
WAIT_MAX = 25.0
REPORT_STATES = ("accepted", "done", "refused", "failed")
ENDED = ("done", "refused", "failed")
DEAD = ("cancelled", "expired")
TEXT_MAX = 500
PUBLIC = ("id", "op", "args", "issued_by", "issued_at", "expires_at")

_conds_lock = threading.Lock()
_conds: dict = {}          # iid -> Condition
_gen: dict = {}            # iid -> how many requests were issued (guarded by its Condition)


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _cond_for(iid: str) -> threading.Condition:
    with _conds_lock:
        c = _conds.get(iid)
        if c is None:
            c = _conds[iid] = threading.Condition()
        return c


def _wake(iid: str) -> None:
    cond = _cond_for(iid)
    with cond:
        _gen[iid] = _gen.get(iid, 0) + 1
        cond.notify_all()


def _clean_args(op: Any, args: Any) -> dict:
    if op not in cs_store.REQUEST_OPS:
        raise BadRequest(f"op must be one of {', '.join(cs_store.REQUEST_OPS)}")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise BadRequest("args must be an object")
    if op == "load-method":
        if set(args) != {"method"} or not cs_rules.valid_method(args.get("method")):
            raise BadRequest('load-method needs {"method": "<NAME>.M"}')
        return {"method": args["method"]}
    if args:
        raise BadRequest(f"{op} takes no arguments")
    return {}


def public(req: dict) -> dict:
    return {k: req.get(k) for k in PUBLIC}


def issue(iid: str, op: str, args: Any, *, by: str, db=None, now=None) -> dict:
    """Record a request for ``iid``'s agent and wake its long-poll."""
    clean = _clean_args(op, args)
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            if store.instruments.get(iid, db=conn) is None:
                raise NotFound(f"unknown instrument {iid!r}")
            req = cs_store.requests.add(iid=iid, op=op, args=clean, by=by, at=iso(now),
                                        expires_at=iso(now + EXPIRES_AFTER), db=conn)
            superseded = (cs_store.requests.cancel_undelivered(iid, except_id=req["id"], db=conn)
                          if op == "abort" else 0)
            store.instrument_events.add(conn, iid, "cs_request", by=by, detail={
                "id": req["id"], "op": op, "args": clean, "superseded": superseded})
    log.info("control request %s (%s) for %s by %s", req["id"], op, iid, by)
    _wake(iid)
    live.publish("instrument", {"instrument_id": iid})
    return req


def wait_for(iid: str, *, wait_s: float, db=None,
             clock: Callable[[], float] = time.monotonic) -> Optional[dict]:
    """The oldest pending request (an abort first), marked delivered, or None
    after ``wait_s`` (0..25) seconds."""
    db = _db(db)
    deadline = clock() + max(0.0, min(float(wait_s), WAIT_MAX))
    cond = _cond_for(iid)
    while True:
        with cond:
            gen = _gen.get(iid, 0)
        req = cs_store.requests.take_next(iid, now=store.now_iso(), db=db)
        if req is not None:
            live.publish("instrument", {"instrument_id": iid})
            return public(req)
        left = deadline - clock()
        if left <= 0:
            return None
        with cond:
            if _gen.get(iid, 0) == gen:
                cond.wait(min(left, 1.0))


def _text(v: Any) -> Optional[str]:
    return v[:TEXT_MAX] if isinstance(v, str) and v else None


def report(iid: str, rid: Any, body: Any, *, db=None, now=None) -> tuple:
    """The agent's outcome for request ``rid``: ``(status, answer)``."""
    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}
    state = body.get("state")
    if state not in REPORT_STATES:
        return 400, {"error": "state must be accepted, done, refused or failed"}
    raw_after = body.get("status_after")
    after = cs_status.clean_block(raw_after) if raw_after is not None else None
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            req = (cs_store.requests.get(rid, db=conn)
                   if isinstance(rid, str) and 0 < len(rid) <= 64 else None)
            if req is None or req["instrument_id"] != iid:
                return 404, {"error": "unknown request"}
            cur = req["state"]
            expires = parse_iso(req.get("expires_at"))
            if cur in ("pending", "delivered") and expires is not None and now >= expires:
                cs_store.requests.update(rid, state="expired", db=conn)
                cur = "expired"
            if cur in DEAD:
                return 409, {"error": f"the request was {cur}; do not run it", "state": cur}
            if cur == state:
                return 200, {"ok": True}
            if cur in ENDED:
                return 409, {"error": f"the request already ended ({cur})", "state": cur}
            fields: dict = {"state": state}
            for key in ("detail", "error"):
                if _text(body.get(key)) is not None:
                    fields[key] = _text(body.get(key))
            if after is not None:
                fields["status_after"] = after
            fields["accepted_at" if state == "accepted" else "finished_at"] = iso(now)
            cs_store.requests.update(rid, db=conn, **fields)
            if state in ENDED:
                store.instrument_events.add(conn, iid, "cs_request", by="agent", detail={
                    "id": rid, "op": req["op"], "state": state, "error": fields.get("error")})
    if after is not None:
        cs_status.record_block(iid, after, db=db, now=now)
    live.publish("instrument", {"instrument_id": iid})
    return 200, {"ok": True}


def expire_due(*, db=None, now=None) -> int:
    """Pending/delivered requests past their 2 minutes become ``expired``."""
    rows = cs_store.requests.expire(now=iso(utc_now(now)), db=_db(db))
    for iid in {r["instrument_id"] for r in rows}:
        live.publish("instrument", {"instrument_id": iid})
    return len(rows)
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_control.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cs_control.py tests/chemstation/test_cs_control.py
git commit -m "v9 H: control requests (issue, long-poll, report, expiry, abort supersedes)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H7: `alerts`: ntfy settings and `enqueue`

**Files:**
- Create: `alerts.py`
- Test: `tests/chemstation/test_alerts.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §12: ntfy settings (the token never shown), enqueue (outbox + the
notification panel, dedupe, events turned off), no Lab IDs in the text."""
from __future__ import annotations

import json

import pytest

from lane_h_helpers import cshub  # noqa: F401

import alerts
import cs_status
import store


def _row(db, aid):
    with store.connection(db) as conn:
        return dict(conn.execute("SELECT * FROM alert_outbox WHERE id=?", (aid,)).fetchone())


@pytest.fixture()
def notes(monkeypatch):
    seen = []
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: seen.append((level, msg)))
    return seen


def test_defaults(cshub):
    assert alerts.settings(db=cshub.db) == {
        "server": "https://ntfy.sh", "topic": None, "has_token": False,
        "events": {e: True for e in alerts.EVENT_NAMES}, "test_sent_at": None,
        "subscribe_url": None}


def test_save_generates_a_topic_and_never_shows_the_token(cshub):
    s = alerts.save_settings({"topic": "generate", "token": "tk_secret_123", "password": "x",
                              "events": {"sequence-started": False}}, by="t", db=cshub.db)
    assert len(s["topic"]) == 24 and s["has_token"] is True
    assert "tk_secret_123" not in json.dumps(s) and "token" not in s
    assert s["subscribe_url"] == f"https://ntfy.sh/{s['topic']}"
    assert s["events"]["sequence-started"] is False and s["events"]["qc-failed"] is True
    assert alerts.save_settings({"token": None}, by="t", db=cshub.db)["has_token"] is True
    assert alerts.save_settings({"token": ""}, by="t", db=cshub.db)["has_token"] is False
    assert alerts.save_settings({"topic": ""}, by="t", db=cshub.db)["topic"] is None


@pytest.mark.parametrize("body", [
    {"server": "http://127.0.0.1:8080"}, {"server": "ntfy.sh"}, {"server": "https://ntfy.sh/x"},
    {"topic": "has space"}, {"token": "a b"}, {"events": {"nope": True}},
    {"events": {"qc-late": "yes"}}, {"colour": 1}, "x"])
def test_bad_settings_are_400(cshub, body):
    with pytest.raises(cs_status.BadRequest):
        alerts.save_settings(body, by="t", db=cshub.db)


def test_enqueue_fills_the_outbox_and_the_panel(cshub, notes):
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2", "minutes": 20}, db=cshub.db)
    row = _row(cshub.db, aid)
    assert row["state"] == "pending" and row["priority"] == "urgent" and row["event"] == "qc-late"
    assert row["click"] == "https://gc.asaplabs.net/instruments/gc2/run"
    assert notes and notes[0][0] == "warning" and row["title"] in notes[0][1]


def test_dedupe_sends_once(cshub, notes):
    first = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, dedupe_key="qc-late:9",
                           db=cshub.db)
    assert first is not None
    assert alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, dedupe_key="qc-late:9",
                          db=cshub.db) is None
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0] == 1
    assert len(notes) == 1


def test_an_event_turned_off_is_recorded_not_sent(cshub, notes):
    alerts.save_settings({"events": {"sequence-started": False}}, by="t", db=cshub.db)
    aid = alerts.enqueue("gc2", "sequence-started", {"instrument": "GC-2", "runs": 4}, db=cshub.db)
    row = _row(cshub.db, aid)
    assert row["state"] == "failed" and "turned off" in row["error"]
    assert notes and notes[0][0] == "info"


def test_no_lab_id_or_customer_reaches_the_outbox(cshub, notes):
    aid = alerts.enqueue("gc2", "qc-failed", {
        "instrument": "GC-2", "cut": "90%", "value": 329.1, "low": 331.5, "high": 338.3,
        "vial": 13, "lab_id": "26-1183", "customer": "Acme Fuels", "name": "26-1183"},
        db=cshub.db)
    row = _row(cshub.db, aid)
    text = row["title"] + row["body"] + "".join(m for _l, m in notes)
    assert "26-1183" not in text and "Acme" not in text


def test_cs_status_alert_reaches_the_outbox(cshub, notes):
    aid = cs_status.alert("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    assert aid is not None and _row(cshub.db, aid)["event"] == "qc-late"


def test_ready_needs_a_topic_and_a_test(cshub):
    assert alerts.ready(db=cshub.db) is False
    alerts.save_settings({"topic": "labtopic123"}, by="t", db=cshub.db)
    assert alerts.ready(db=cshub.db) is False
    alerts._save(dict(alerts._load(cshub.db), test_sent_at=store.now_iso()), cshub.db)
    assert alerts.ready(db=cshub.db) is True
    alerts.save_settings({"topic": "othertopic"}, by="t", db=cshub.db)   # a new topic needs a new test
    assert alerts.ready(db=cshub.db) is False
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_alerts.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'alerts'`.

- [ ] **Step 3: Write `alerts.py`** (the Sender, `post_ntfy` and `send_test` come in H8)

```python
"""alerts.py: phone alerts by ntfy, and the hub's notification panel (v9, spec §12).

Settings live in ``settings_kv["alerts_ntfy"]`` as JSON ``{server, topic,
token, events, test_sent_at}``; ``settings()`` never returns the token, and
the diagnostics bundle redacts the topic and the token. ``enqueue`` composes
the text with ``alerts_text.compose`` (no Lab IDs or customer names), adds one
``alert_outbox`` row (``dedupe_key``: at most once) and the same words to the
notification panel. The ``Sender`` thread (H8) posts due rows. An event turned
off still gets its row, marked failed at once, so its dedupe key holds; with
no topic the Sender marks rows failed quietly (Contract note 8)."""
from __future__ import annotations

import json
import logging
import re
import secrets
import urllib.parse
from typing import Any, Optional

import admin_auth
import alerts_text
import cs_store
import lem_machines
import store
from cs_status import BadRequest, iso, utc_now

log = logging.getLogger("alerts")

KEY = "alerts_ntfy"
DEFAULT_SERVER = "https://ntfy.sh"
TOPIC_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,200}")
EVENT_NAMES = tuple(e for e in alerts_text.EVENTS if e != "test")
LEVELS = {"urgent": "warning", "high": "warning"}          # anything else: "info"
TURNED_OFF = "this alert is turned off in Settings → Alerts"
ALLOWED = frozenset({"server", "topic", "token", "events", "password"})


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _load(db) -> dict:
    raw = store.settings_kv.get(KEY, db=db)
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    if not isinstance(val, dict):
        val = {}
    events = val.get("events") if isinstance(val.get("events"), dict) else {}
    topic = val.get("topic")
    token = val.get("token")
    server = val.get("server")
    return {"server": server if lem_machines.valid_url(server) else DEFAULT_SERVER,
            "topic": topic if isinstance(topic, str) and TOPIC_RE.fullmatch(topic) else None,
            "token": token if isinstance(token, str) and TOKEN_RE.fullmatch(token) else None,
            "events": {e: bool(events.get(e, True)) for e in EVENT_NAMES},
            "test_sent_at": val.get("test_sent_at") if isinstance(val.get("test_sent_at"), str)
            else None}


def _save(conf: dict, db) -> None:
    store.settings_kv.set(KEY, json.dumps(conf, sort_keys=True), db=db)


def settings(*, db=None) -> dict:
    """``GET /api/alerts/settings``: the topic is shown, the token never."""
    c = _load(_db(db))
    return {"server": c["server"], "topic": c["topic"], "has_token": bool(c["token"]),
            "events": dict(c["events"]), "test_sent_at": c["test_sent_at"],
            "subscribe_url": f"{c['server']}/{c['topic']}" if c["topic"] else None}


def ready(*, db=None) -> bool:
    """Run setup item 6: a topic is set and a test was sent to it."""
    c = _load(_db(db))
    return bool(c["topic"] and c["test_sent_at"])


def save_settings(body: Any, *, by: str, db=None) -> dict:
    """Admin: change ``server`` (bare http(s)://host[:port], not this machine),
    ``topic`` (``"generate"`` = 24 random URL-safe characters, ``""`` clears),
    ``token`` (``None`` keeps, ``""`` clears) and ``events`` ({event: bool})."""
    if not isinstance(body, dict):
        raise BadRequest("expected a JSON object")
    unknown = set(body) - ALLOWED
    if unknown:
        raise BadRequest(f"unknown alert settings: {', '.join(sorted(unknown))}")
    db = _db(db)
    conf = _load(db)
    if "server" in body:
        s = body["server"]
        if s in (None, ""):
            conf["server"] = DEFAULT_SERVER
        elif isinstance(s, str) and lem_machines.valid_setting_url(s.rstrip("/")):
            conf["server"] = s.rstrip("/")
        else:
            raise BadRequest("server must be https://host or https://host:port (no path), "
                             "and not this machine")
    if "topic" in body:
        t = body["topic"]
        if t in (None, ""):
            conf["topic"], conf["test_sent_at"] = None, None
        elif t == "generate":
            conf["topic"], conf["test_sent_at"] = secrets.token_urlsafe(18), None
        elif isinstance(t, str) and TOPIC_RE.fullmatch(t):
            if t != conf["topic"]:
                conf["topic"], conf["test_sent_at"] = t, None
        else:
            raise BadRequest('topic must be 1-64 letters, digits, _ or -, or "generate"')
    if "token" in body:
        tok = body["token"]
        if tok == "":
            conf["token"] = None
        elif isinstance(tok, str) and TOKEN_RE.fullmatch(tok):
            conf["token"] = tok
        elif tok is not None:
            raise BadRequest("token must be printable text without spaces, at most 200 characters")
    if "events" in body:
        ev = body["events"]
        if not isinstance(ev, dict) or any(k not in EVENT_NAMES or not isinstance(v, bool)
                                           for k, v in ev.items()):
            raise BadRequest("events must map known alert events to true or false")
        conf["events"].update(ev)
    _save(conf, db)
    log.warning("alert settings changed by %s (topic %s, token %s)", by,
                "set" if conf["topic"] else "none", "set" if conf["token"] else "none")
    return settings(db=db)


def _click(iid: Optional[str], db) -> str:
    base = admin_auth.effective_hub_url(db=db).rstrip("/")
    return f"{base}/instruments/{urllib.parse.quote(iid, safe='')}/run" if iid else base


def _notify(level: str, message: str) -> None:
    """The hub's notification panel (never raises)."""
    try:
        import notifications
        notifications.get_store().add(level, message)
    except Exception:  # noqa: BLE001
        log.exception("alerts: the notification panel is unavailable")


def enqueue(iid: Optional[str], event: str, facts: dict, *, dedupe_key: Optional[str] = None,
            db=None, now=None) -> Optional[int]:
    """Queue one alert: an outbox row plus the notification panel. ``None``
    when ``dedupe_key`` was used before (nothing is added). Call only after
    the change it reports has committed (``cs_status.alert`` does)."""
    db = _db(db)
    now = utc_now(now)
    title, body, priority = alerts_text.compose(event, facts or {})
    aid = cs_store.outbox.add(at=iso(now), iid=iid, event=event, title=title, body=body,
                              priority=priority, click=_click(iid, db), dedupe_key=dedupe_key,
                              db=db)
    if aid is None:
        return None
    if event != "test" and not _load(db)["events"].get(event, True):
        cs_store.outbox.failed(aid, error=TURNED_OFF, db=db)
    _notify(LEVELS.get(priority, "info"), f"{title}. {body}")
    return aid
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_alerts.py tests/chemstation/test_cs_status.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add alerts.py tests/chemstation/test_alerts.py
git commit -m "v9 H: ntfy alert settings and enqueue (outbox + notification panel, dedupe)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H8: `alerts`: the ntfy POST, the `Sender` thread and `send_test`

**Files:**
- Modify: `alerts.py`
- Test: `tests/chemstation/test_alerts_sender.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §12 delivery: ntfy POST format (Title, Priority, Click, Tags, body
text), retries 30 s / 2 min / 10 min / 30 min then failed and ONE
notification, no topic in any error text, send_test against a local stub."""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lane_h_helpers import cshub, utcnow  # noqa: F401

import alerts
import cs_status
import store

TOPIC = "labtopic123"


class Ntfy:
    def __init__(self):
        self.seen = []
        self.code = 200
        ntfy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                ntfy.seen.append((self.command, self.path, self.headers, self.rfile.read(n)))
                data = json.dumps({"id": "x"}).encode()
                self.send_response(ntfy.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def ntfy():
    n = Ntfy()
    yield n
    n.close()


def _configure(db, server, *, token=None):
    """Straight into settings_kv: save_settings refuses a loopback server."""
    alerts._save(dict(alerts._load(db), server=server, topic=TOPIC, token=token), db)


def _row(db, aid):
    with store.connection(db) as conn:
        return dict(conn.execute("SELECT * FROM alert_outbox WHERE id=?", (aid,)).fetchone())


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)


def test_the_post_format(ntfy):
    alerts.post_ntfy(ntfy.url, TOPIC, "tok_1", {
        "title": "GC-2: QC failed, sequence held", "priority": "urgent",
        "body": "AF26 90% read 329.1 (limits 331.5–338.3).",
        "click": "https://gc.asaplabs.net/instruments/gc2/run"})
    method, path, headers, body = ntfy.seen[0]
    assert (method, path) == ("POST", f"/{TOPIC}")
    assert headers["Title"] == "GC-2: QC failed, sequence held"
    assert headers["Priority"] == "urgent" and headers["Tags"] == "rotating_light"
    assert headers["Click"] == "https://gc.asaplabs.net/instruments/gc2/run"
    assert headers["Authorization"] == "Bearer tok_1"
    assert headers["User-Agent"].startswith("gc-hub/")
    assert body.decode("utf-8") == "AF26 90% read 329.1 (limits 331.5–338.3)."


def test_a_non_ascii_title_is_rfc2047(ntfy):
    alerts.post_ntfy(ntfy.url, TOPIC, None, {"title": "GC-2 – late", "priority": "default",
                                             "body": "x", "click": None})
    headers = ntfy.seen[0][2]
    assert "Authorization" not in headers and "Click" not in headers
    enc = headers["Title"]
    assert enc.startswith("=?UTF-8?B?") and enc.endswith("?=")
    assert base64.b64decode(enc[10:-2]).decode("utf-8") == "GC-2 – late"


def test_the_sender_posts_due_alerts(cshub, ntfy):
    _configure(cshub.db, ntfy.url)
    a = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    b = alerts.enqueue("gc2", "sequence-finished", {"instrument": "GC-2", "runs": 4}, db=cshub.db)
    assert alerts.Sender(cshub.db).run_once() == 2
    assert {_row(cshub.db, a)["state"], _row(cshub.db, b)["state"]} == {"sent"}
    assert len(ntfy.seen) == 2


def test_with_no_topic_rows_fail_quietly(cshub):
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    notes = []
    assert alerts.Sender(cshub.db, notifier=lambda l, m: notes.append(m)).run_once() == 0
    assert _row(cshub.db, aid)["state"] == "failed" and notes == []
    assert _row(cshub.db, aid)["error"] == alerts.NOT_SET_UP


def test_retries_then_failed_and_one_notification(cshub):
    _configure(cshub.db, "https://ntfy.example")
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    calls, notes = [], []

    def post(*a, **k):
        calls.append(1)
        raise TimeoutError("slow")

    s = alerts.Sender(cshub.db, post=post, notifier=lambda l, m: notes.append((l, m)))
    t = utcnow() + timedelta(seconds=1)
    for n, gap in enumerate((timedelta(seconds=30), timedelta(minutes=2),
                             timedelta(minutes=10), timedelta(minutes=30)), start=1):
        assert s.run_once(now=t) == 0
        row = _row(cshub.db, aid)
        assert row["state"] == "pending" and row["tries"] == n
        assert cs_status.parse_iso(row["next_try_at"]) == t + gap
        s.run_once(now=t + gap - timedelta(seconds=1))      # not due yet: no call
        assert len(calls) == n
        t = t + gap
    s.run_once(now=t)
    assert _row(cshub.db, aid)["state"] == "failed" and len(calls) == 5
    assert len(notes) == 1 and notes[0][0] == "error"
    s.run_once(now=t + timedelta(hours=2))
    assert len(calls) == 5 and len(notes) == 1


def test_error_text_never_names_the_topic(cshub):
    _configure(cshub.db, "https://ntfy.example")
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)

    def post(server, topic, token, alert):
        raise urllib.error.HTTPError(f"{server}/{topic}", 500, f"boom {topic}", {}, None)

    alerts.Sender(cshub.db, post=post).run_once(now=utcnow() + timedelta(seconds=1))
    row = _row(cshub.db, aid)
    assert row["error"] == "ntfy answered HTTP 500" and TOPIC not in row["error"]


def test_send_test(cshub, ntfy):
    _configure(cshub.db, ntfy.url)
    out = alerts.send_test(by="Ryan (10.0.0.5)", db=cshub.db)
    assert out["ok"] is True and out["sent_at"]
    assert ntfy.seen[0][2]["Priority"] == "default"
    assert alerts.ready(db=cshub.db) is True


def test_a_failed_test_says_why(cshub, ntfy):
    _configure(cshub.db, ntfy.url)
    ntfy.code = 500
    assert alerts.send_test(by="t", db=cshub.db) == {"ok": False, "error": "ntfy answered HTTP 500"}
    assert alerts.ready(db=cshub.db) is False


def test_a_test_needs_a_topic(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        alerts.send_test(by="t", db=cshub.db)
    assert exc.value.reason == "no-topic"


def test_the_thread_starts_and_stops(cshub):
    s = alerts.Sender(cshub.db)
    s.start(interval=0.05)
    assert s.is_alive()
    s.stop(timeout=2)
    time.sleep(0.1)
    assert not s.is_alive()
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_alerts_sender.py -q`
Expected: FAIL with `AttributeError: module 'alerts' has no attribute 'post_ntfy'`.

- [ ] **Step 3: Implement** — add to `alerts.py`'s imports `import base64`, `import threading`, `import time`, `import urllib.error`, `from datetime import datetime, timedelta, timezone`, `from typing import Callable`, and change `from cs_status import BadRequest, iso, utc_now` to `from cs_status import BadRequest, Refused, iso, utc_now`; then append:

```python
# ── delivery ────────────────────────────────────────────────────────────────

RETRY = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30))
TIMEOUT_SECONDS = 8
NOT_SET_UP = "ntfy is not set up (no topic)"
TAGS = {"urgent": "rotating_light", "high": "warning", "default": "information_source"}


def _header_text(text: str) -> str:
    """A header value: ASCII as is, else RFC 2047 (ntfy decodes it)."""
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(text.encode("utf-8")).decode("ascii") + "?="


def post_ntfy(server: str, topic: str, token: Optional[str], alert: dict, *,
              timeout: float = TIMEOUT_SECONDS) -> None:
    """One ntfy publish: POST <server>/<topic>, body = the text, headers Title,
    Priority, Tags, Click (and the access token). Raises on any failure."""
    headers = {"Title": _header_text(alert["title"]), "Priority": alert["priority"],
               "Tags": TAGS.get(alert["priority"], TAGS["default"]),
               "Content-Type": "text/plain; charset=utf-8"}
    if alert.get("click"):
        headers["Click"] = alert["click"]
    if token:
        headers["Authorization"] = f"Bearer {token}"
    lem_machines.fetch_bytes(f"{server.rstrip('/')}/{topic}", method="POST",
                             data=alert["body"].encode("utf-8"), headers=headers,
                             timeout=timeout, max_bytes=64 * 1024)


def _reason(exc: BaseException) -> str:
    """Why a publish failed, in words that never carry the URL (the topic is a secret)."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"ntfy answered HTTP {exc.code}"
    if isinstance(exc, TimeoutError):
        return f"ntfy did not answer within {TIMEOUT_SECONDS} s"
    if isinstance(exc, lem_machines.Unreadable):
        return "ntfy's answer could not be read"
    return "ntfy could not be reached"


class Sender:
    """The hub thread that posts due ``alert_outbox`` rows (spec §12): retries
    at 30 s, 2 min, 10 min and 30 min, then ``failed`` and one notification.
    Never blocks the Worker, a request or the gate."""

    def __init__(self, db, *, post: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time, notifier: Optional[Callable] = None):
        self.db = db
        self.post = post or post_ntfy
        self.clock = clock
        self.notifier = notifier
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def run_once(self, now: Optional[datetime] = None) -> int:
        now = now or datetime.fromtimestamp(self.clock(), timezone.utc)
        conf = _load(self.db)
        sent = 0
        for a in cs_store.outbox.due(now=iso(now), limit=20, db=self.db):
            if not conf["topic"]:
                cs_store.outbox.failed(a["id"], error=NOT_SET_UP, db=self.db)
                continue
            try:
                self.post(conf["server"], conf["topic"], conf["token"], a)
            except Exception as exc:  # noqa: BLE001 - every failure is retried
                self._failed_try(a, exc, now)
                continue
            cs_store.outbox.sent(a["id"], at=iso(now), db=self.db)
            sent += 1
        return sent

    def _failed_try(self, a: dict, exc: BaseException, now: datetime) -> None:
        error = _reason(exc)
        tries = int(a.get("tries") or 0)
        if tries < len(RETRY):
            cs_store.outbox.retry(a["id"], next_try_at=iso(now + RETRY[tries]), error=error,
                                  db=self.db)
            log.warning("alerts: alert %s not sent (%s); retry %d of %d", a["id"], error,
                        tries + 1, len(RETRY))
            return
        cs_store.outbox.failed(a["id"], error=error, db=self.db)
        msg = (f"A phone alert could not be sent after {tries + 1} tries ({error}): "
               f"{a['title']}. Check Settings → Alerts.")
        log.error("alerts: %s", msg)
        if self.notifier is not None:
            try:
                self.notifier("error", msg)
            except Exception:  # noqa: BLE001
                log.exception("alerts: notifier failed")

    def start(self, interval: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001 - the loop must survive
                    log.exception("alerts: send pass failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="gc-alert-sender", daemon=True)
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)


def send_test(*, by: str, db=None) -> dict:
    """Settings → Alerts → Send test: one publish now (8 s at most), recorded
    for run setup item 6 when it worked."""
    db = _db(db)
    conf = _load(db)
    if not conf["topic"]:
        raise Refused("no-topic", "Set a topic first (Generate makes one).")
    title, body, priority = alerts_text.compose("test", {})
    try:
        post_ntfy(conf["server"], conf["topic"], conf["token"],
                  {"title": title, "body": body, "priority": priority, "click": _click(None, db)})
    except Exception as exc:  # noqa: BLE001
        log.warning("alerts: test by %s failed: %s", by, _reason(exc))
        return {"ok": False, "error": _reason(exc)}
    conf["test_sent_at"] = store.now_iso()
    _save(conf, db)
    log.info("alerts: test sent by %s", by)
    return {"ok": True, "sent_at": conf["test_sent_at"]}
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_alerts_sender.py tests/chemstation/test_alerts.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add alerts.py tests/chemstation/test_alerts_sender.py
git commit -m "v9 H: ntfy Sender with retries, POST format, send_test

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H9: `qc_check`: LEM limits (cache, last good) and the pairing record

**Files:**
- Create: `qc_check.py`
- Test: `tests/chemstation/test_qc_limits.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §9 limits and pairing: LEM's effective_specs for the GC's machine,
kept in settings_kv (last good, survives a restart), 60 s in memory, 30 s
back-off after a failure, never fetched with fetch=False; PAIRING_KEY records
every test that ever matched, and how."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from lane_h_helpers import UID2, cshub, lem_payload, machine, target_tests, utcnow  # noqa: F401

import cs_settings
import qc_check
import store
from test_lem_machines import Stub


def _counting(payload):
    calls = []

    def fetch(url):
        calls.append(url)
        return payload
    return fetch, calls


def test_a_fetch_is_parsed_kept_and_cached(cshub):
    fetch, calls = _counting(lem_payload())
    specs = qc_check.limits("gc2", db=cshub.db, fetch=fetch)
    assert specs.uid == UID2 and len(specs.targets["af26"]) == 5
    stored = json.loads(store.settings_kv.get(qc_check.LIMITS_KEY.format(uid=UID2), db=cshub.db))
    assert stored["machine"]["machine_uid"] == UID2 and stored["fetched_at"]
    qc_check.limits("gc2", db=cshub.db, fetch=fetch)
    assert len(calls) == 1                                   # 60 s in memory


def test_a_failed_fetch_falls_back_to_the_last_good(cshub):
    cshub.seed_limits(at=utcnow() - timedelta(hours=3))

    def boom(url):
        raise TimeoutError("LEM down")
    specs = qc_check.limits("gc2", db=cshub.db, fetch=boom)
    assert specs is not None and utcnow() - specs.fetched_at > timedelta(hours=2)


def test_the_failure_back_off(cshub):
    calls = []

    def boom(url):
        calls.append(url)
        raise TimeoutError("LEM down")
    qc_check.limits("gc2", db=cshub.db, fetch=boom)
    qc_check.limits("gc2", db=cshub.db, fetch=boom)
    assert len(calls) == 1


def test_fetch_false_never_fetches(cshub):
    assert qc_check.limits("gc2", db=cshub.db, fetch=False) is None
    cshub.seed_limits()
    assert qc_check.limits("gc2", db=cshub.db, fetch=False).uid == UID2


def test_no_lem_machine_no_limits(cshub):
    assert qc_check.limits("gc1", db=cshub.db, fetch=lambda url: lem_payload()) is None


def test_the_default_fetch_reads_lem(cshub, monkeypatch):
    stub = Stub()
    try:
        stub.body = lem_payload()
        monkeypatch.setenv("LEM_URL", stub.url)
        assert qc_check.limits("gc2", db=cshub.db).uid == UID2
        assert stub.paths == ["/api/machines"]
    finally:
        stub.close()


def _corrected_payload(delta=1.5):
    p = lem_payload()
    for m in p["machines"]:
        for s in m["effective_specs"]:
            s["correction"] = delta
    return p


def test_pairing_records_every_match_and_its_form(cshub):
    row = {"Lab ID": "AF26"}
    for s in machine()["effective_specs"]:
        row[cs_settings.default_qc_column(s["test_name"])] = round(s["last_qc_value"] - 1.5, 2)
    cshub.final_sample("gc2", "AF26", "2026-12-01 09:58:27", row)
    payload = _corrected_payload()
    out = qc_check.pairing("gc2", db=cshub.db, fetch=lambda url: payload)
    assert len(out) == 5 and {e["state"] for e in out} == {"matches"}
    rec = json.loads(store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"), db=cshub.db))
    assert set(rec) == set(target_tests())
    assert {r["form"] for r in rec.values()} == {"corrected"}
    assert qc_check.forms_for("gc2", db=cshub.db) == {t: "corrected" for t in target_tests()}
    assert qc_check.ever_matched("gc2", target_tests(), db=cshub.db) == \
        {t: True for t in target_tests()}


def test_unknown_never_removes_a_match(cshub):
    cshub.seed_pairing()
    before = store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"), db=cshub.db)
    out = qc_check.pairing("gc2", db=cshub.db, fetch=lambda url: lem_payload())
    assert {e["state"] for e in out} == {"unknown"}
    assert store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"), db=cshub.db) == before


def test_no_specs_no_pairing(cshub):
    assert qc_check.pairing("gc1", db=cshub.db) == []
    assert qc_check.ever_matched("gc2", ["x"], db=cshub.db) == {"x": False}
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_limits.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'qc_check'`.

- [ ] **Step 3: Write `qc_check.py`** (verdicts and QC only are added in H18–H20)

```python
"""qc_check.py: QC verdicts against LEM's limits, and QC only (v9; spec §9, §11).

Limits (``limits``): LEM's ``effective_specs`` for the instrument's
``lem_machine_uid``, fetched server-side and read-only through
``lem_machines.fetch_json`` (8 s, 1 MB, gc-hub User-Agent, no proxy), 60 s in
memory, 30 s back-off after a failure, the last good answer per machine in
``settings_kv["lem_qc:<uid>"]`` (survives a restart; ``qc_gate.judge``
refuses limits older than 24 h). ``fetch=False`` never touches the network:
the gate's path, which runs inside a transaction (Contract note 6).

Pairing (``pairing``): ``qc_gate.pairing_check`` of LEM's ``last_qc_value``
against the hub's own result for that injection; every test that matches is
recorded in ``settings_kv[PAIRING_KEY]`` (never removed), and ``judge`` takes
its forms from there (a test never matched: "corrected")."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Optional

import admin_auth
import cs_settings
import cs_store
import lem_machines
import qc_gate
import store
from cs_status import iso, parse_iso, utc_now

log = logging.getLogger("qc_check")

LIMITS_KEY = "lem_qc:{uid}"
PAIRING_KEY = "cs_pairing:{iid}"
MEMORY_SECONDS = 60.0
RETRY_AFTER_FAILURE_SECONDS = 30.0
HUB_ROW_SLACK = timedelta(seconds=60)

_lock = threading.Lock()
_memory: dict = {}        # uid -> (monotonic, QcSpecs)
_failed: dict = {}        # uid -> monotonic of the last failed fetch
_clock = time.monotonic


def reset_cache() -> None:
    """Tests only."""
    with _lock:
        _memory.clear()
        _failed.clear()


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _conf() -> dict:
    import settings
    return settings.load_settings()


def _default_fetch(base_url: str) -> Any:
    return lem_machines.fetch_json(base_url + lem_machines.PATH)


def _machine_entry(payload: Any, uid: str) -> Optional[dict]:
    machines = payload.get("machines") if isinstance(payload, dict) else None
    for m in machines or []:
        if isinstance(m, dict) and m.get("machine_uid") == uid:
            return m
    return None


def _last_good(uid: str, db) -> Optional[qc_gate.QcSpecs]:
    raw = store.settings_kv.get(LIMITS_KEY.format(uid=uid), db=db)
    try:
        val = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(val, dict) or not isinstance(val.get("machine"), dict):
        return None
    at = parse_iso(val.get("fetched_at"))
    if at is None:
        return None
    return qc_gate.parse_qc_specs({"machines": [val["machine"]]}, uid, at)


def limits(iid: str, *, db=None, now=None, fetch=None) -> Optional[qc_gate.QcSpecs]:
    """LEM's QC specs for this GC's machine. ``fetch``: None = LEM over the
    network, a callable ``(base_url) -> payload`` (tests), False = memory and
    the last good answer only."""
    db = _db(db)
    now = utc_now(now)
    row = store.instruments.get(iid, db=db)
    uid = (row or {}).get("lem_machine_uid")
    if not uid:
        return None
    with _lock:
        hit = _memory.get(uid)
        if hit is not None and _clock() - hit[0] <= MEMORY_SECONDS:
            return hit[1]
        failed_at = _failed.get(uid)
    if fetch is not False and (failed_at is None
                               or _clock() - failed_at >= RETRY_AFTER_FAILURE_SECONDS):
        specs, payload = None, None
        try:
            payload = (fetch or _default_fetch)(lem_machines.resolve_url(_conf()))
            specs = qc_gate.parse_qc_specs(payload, uid, now)
        except Exception as exc:  # noqa: BLE001 - LEM down: the last good answer
            log.warning("qc_check: LEM limits for %s not fetched (%s)", uid, type(exc).__name__)
        if specs is not None:
            store.settings_kv.set(LIMITS_KEY.format(uid=uid), json.dumps(
                {"machine": _machine_entry(payload, uid), "fetched_at": iso(now)}), db=db)
            with _lock:
                _memory[uid] = (_clock(), specs)
                _failed.pop(uid, None)
            return specs
        with _lock:
            _failed[uid] = _clock()
    return _last_good(uid, db)


# ── the pairing record ──────────────────────────────────────────────────────

def _pairing_record(iid: str, db) -> dict:
    raw = store.settings_kv.get(PAIRING_KEY.format(iid=iid), db=db)
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    if not isinstance(val, dict):
        return {}
    return {k: v for k, v in val.items()
            if isinstance(k, str) and isinstance(v, dict) and v.get("form") in ("raw", "corrected")}


def forms_for(iid: str, *, db=None) -> dict:
    """``{test: "raw"|"corrected"}`` for ``qc_gate.judge`` (only tests that matched)."""
    return {t: r["form"] for t, r in _pairing_record(iid, _db(db)).items()}


def ever_matched(iid: str, tests, *, db=None) -> dict:
    rec = _pairing_record(iid, _db(db))
    return {t: t in rec for t in tests}


def _results_of(text: Any) -> Optional[dict]:
    if isinstance(text, dict):
        return text
    try:
        val = json.loads(text) if text else None
    except ValueError:
        return None
    return val if isinstance(val, dict) else None


def _hub_row(iid: str, specs: qc_gate.QcSpecs, qc_cf: str, db) -> Optional[dict]:
    """The hub's result row for LEM's ``last_qc_at`` injection (± 60 s), or None."""
    stamps = [sp.last_qc_at for (n, _t), sp in specs.specs.items() if n == qc_cf and sp.last_qc_at]
    if not stamps:
        return None
    try:
        when = datetime.fromisoformat(max(stamps).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is not None:
        when = when.astimezone().replace(tzinfo=None)
    when = when.replace(microsecond=0)
    lo, hi = store.local_dt(when - HUB_ROW_SLACK), store.local_dt(when + HUB_ROW_SLACK)
    with store.connection(db) as conn:
        r = conn.execute(
            "SELECT r.results FROM samples s JOIN sample_results r "
            "ON r.sample_id=s.id AND r.revision=s.current_revision "
            "WHERE s.instrument_id=? AND s.lab_id=? COLLATE NOCASE AND s.status='final' "
            "AND s.injection_dt BETWEEN ? AND ? ORDER BY s.injection_dt DESC LIMIT 1",
            (iid, specs.names.get(qc_cf, qc_cf), lo, hi)).fetchone()
    return _results_of(r[0]) if r else None


def _record_matches(iid: str, result: list, now: datetime, db) -> None:
    rec = _pairing_record(iid, db)
    changed = False
    for e in result:
        if e.get("state") != "matches" or e.get("form") not in ("raw", "corrected"):
            continue
        cur = rec.get(e["test"])
        if cur and cur.get("form") == e["form"] and cur.get("column") == e.get("column"):
            continue
        rec[e["test"]] = {"at": iso(now), "form": e["form"], "column": e.get("column")}
        changed = True
    if changed:
        store.settings_kv.set(PAIRING_KEY.format(iid=iid), json.dumps(rec, sort_keys=True), db=db)


def pairing(iid: str, *, db=None, now=None, fetch=None) -> list:
    """``qc_gate.pairing_check`` for this GC's QC sample (LEM's first), with
    every match recorded in ``PAIRING_KEY``; ``[]`` when LEM has no answer."""
    db = _db(db)
    now = utc_now(now)
    specs = limits(iid, db=db, now=now, fetch=fetch)
    if specs is None or not specs.targets:
        return []
    qc_cf = next(iter(specs.targets))
    inst = cs_store.cs_instrument.get(iid, db=db)
    columns = cs_settings.qc_columns_for(inst["settings"], specs.targets[qc_cf])
    result = qc_gate.pairing_check(specs, specs.names.get(qc_cf, qc_cf), columns,
                                   _hub_row(iid, specs, qc_cf, db))
    _record_matches(iid, result, now, db)
    return result
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_limits.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add qc_check.py tests/chemstation/test_qc_limits.py
git commit -m "v9 H: LEM QC limits (cache, last good, no fetch in the gate) and the pairing record

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H10: `run_setup`: the checklist, `control_ok`, ticks, the trial, the settings and switch

**Files:**
- Create: `run_setup.py`
- Test: `tests/chemstation/test_run_setup.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §14: the checklist from live facts, control_ok (items 1, 2, 3, 5, 8 and
the switch; never a network fetch), ticks 7 and 9 only, the supervised trial,
and the settings + control switch route's service."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: F401

import alerts
import cs_settings
import cs_status
import cs_store
import qc_check
import run_setup
import store


def _events(db, kind):
    return [e for e in store.instrument_events.list("gc2", db=db) if e["kind"] == kind]


def _alerts_ready(db):
    alerts._save(dict(alerts._load(db), topic="labtopic123", test_sent_at=store.now_iso()), db)


def test_a_new_gc_is_not_ready(cshub):
    cl = run_setup.checklist("gc2", db=cshub.db, now=utcnow())
    assert cl["total"] == 10 and [i["item"] for i in cl["items"]] == list(range(1, 11))
    assert cl["control_enabled"] is False and cl["trial"] is None
    ok, item = run_setup.control_ok("gc2", db=cshub.db, now=utcnow())
    assert ok is False


def test_ready_passes_the_control_items_for_real(cshub):
    cshub.ready()
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)


def test_control_ok_never_fetches(cshub, monkeypatch):
    cshub.ready()

    def no_network(url):
        raise AssertionError("the gate must not fetch")
    monkeypatch.setattr(qc_check, "_default_fetch", no_network)
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)


def test_consent_off_at_the_pc_fails_item_8(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, control_enabled=False))
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 8)


def test_chemstation_gone_fails_item_2(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, bridge="no-chemstation"))
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 2)


def test_chemstations_own_name_counts_for_item_2(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, inst_name="Instrument 2"))
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 2)
    out = run_setup.save_settings("gc2", {"settings": {"cs_inst_name": "Instrument 2"}},
                                  by="Ryan", db=cshub.db)
    assert out["settings"]["cs_inst_name"] == "Instrument 2"
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)


def test_the_switch_off_holds_without_an_item(cshub):
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, None)


def test_only_items_7_and_9_are_ticked(cshub):
    cl = run_setup.tick_item("gc2", 7, done=True, by="Ryan (10.0.0.5)", db=cshub.db)
    assert next(i for i in cl["items"] if i["item"] == 7)["done"] is True
    assert _events(cshub.db, "cs_setup_ticked")[0]["detail"] == {"item": 7, "done": True}
    run_setup.tick_item("gc2", 7, done=False, by="Ryan", db=cshub.db)
    assert not (cs_store.checklist.get("gc2", db=cshub.db).get(7) or {}).get("done_by")
    for item, done in ((5, True), (True, True), (9, "yes")):
        with pytest.raises(cs_status.BadRequest):
            run_setup.tick_item("gc2", item, done=done, by="t", db=cshub.db)


def test_the_trial(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        run_setup.trial("gc2", confirm="GC-9", end=False, by="t", db=cshub.db)
    assert exc.value.reason == "confirm"
    with pytest.raises(cs_status.Refused) as exc:
        run_setup.trial("gc2", confirm=" gc-2 ", end=False, by="t", db=cshub.db)
    assert exc.value.reason == "trial-not-allowed"
    cshub.ready()
    _alerts_ready(cshub.db)
    run_setup.tick_item("gc2", 7, done=True, by="t", db=cshub.db)
    now = utcnow()
    cl = run_setup.trial("gc2", confirm=" gc-2 ", end=False, by="Ryan", db=cshub.db, now=now)
    assert cl["trial"]["by"] == "Ryan"
    assert cs_status.parse_iso(cl["trial"]["until"]) == now + timedelta(minutes=60)
    cl = run_setup.trial("gc2", confirm="", end=True, by="Ryan", db=cshub.db)
    assert cl["trial"] is None and len(_events(cshub.db, "cs_trial")) == 2


def test_save_settings_merges_and_audits(cshub):
    out = run_setup.save_settings("gc2", {"settings": {"bridge_enabled": True, "tray_size": 50},
                                          "password": "x"}, by="Ryan", db=cshub.db)
    assert out["settings"]["tray_size"] == 50 and out["settings"]["bridge_enabled"] is True
    out = run_setup.save_settings("gc2", {"settings": {"cal_name": "CAL 1"}}, by="Ryan", db=cshub.db)
    assert out["settings"]["tray_size"] == 50 and out["settings"]["cal_name"] == "CAL 1"
    assert len(_events(cshub.db, "cs_settings_saved")) == 2
    with pytest.raises(cs_settings.CsSettingsError):
        run_setup.save_settings("gc2", {"settings": {"tray_size": 0}}, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        run_setup.save_settings("gc2", {"colour": 1}, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        run_setup.save_settings("nope", {}, by="Ryan", db=cshub.db)


def test_the_switch_needs_items_1_to_9(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=cshub.db)
    assert exc.value.reason == "checklist"
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    _alerts_ready(cshub.db)
    for item in (7, 9):
        run_setup.tick_item("gc2", item, done=True, by="t", db=cshub.db)
    out = run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=cshub.db)
    assert out["control_enabled"] is True
    out = run_setup.save_settings("gc2", {"control_enabled": False}, by="Ryan", db=cshub.db)
    assert out["control_enabled"] is False
    assert len(_events(cshub.db, "cs_control_changed")) == 2
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_run_setup.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'run_setup'`.

- [ ] **Step 3: Write `run_setup.py`**

```python
"""run_setup.py: the run setup checklist per GC (v9, spec §14).

``_facts`` gathers what ``run_setup_rules.items`` needs (master §3.8);
``checklist`` is the page's answer (it may fetch LEM); ``control_ok`` is the
gate's (``fetch=False``: no network inside the gate's transaction). Items 7
and 9 are ticked by a person (``tick_item``); the supervised trial opens a
60-minute window (``trial``); ``save_settings`` is the settings + control
switch route (Contract note 20)."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

import admin_auth
import alerts
import cs_settings
import cs_status
import cs_store
import live
import qc_check
import run_setup_rules
import store
from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now

log = logging.getLogger("run_setup")

TRIAL_MINUTES = 60
TICKABLE = (7, 9)
SWITCH_ITEMS = tuple(range(1, 10))
ALLOWED = frozenset({"settings", "control_enabled", "password"})


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _inst(iid: str, db) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=db)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return inst


def _last_started_run(iid: str, db) -> Optional[dict]:
    best = None
    for s in cs_store.sequences.list_for(iid, states=None, limit=5, db=db):
        for r in cs_store.runs.list_for(s["id"], db=db):
            if r.get("started_at") and (best is None or r["started_at"] > best["started_at"]):
                best = r
    return best


def _tries(iid: str, db) -> dict:
    """Item 9's list: the last try of each control (``{op: {at, state, error}|None}``)."""
    out: dict = {}
    for op, r in cs_store.requests.last_by_op(iid, db=db).items():
        out[op] = {"at": r.get("finished_at") or r.get("issued_at"), "state": r.get("state"),
                   "error": r.get("error")}
    run = _last_started_run(iid, db)
    out["run-vial"] = ({"at": run["started_at"], "state": run["state"],
                        "error": run.get("state_detail")} if run else None)
    paused = store.instrument_events.latest_by_kind(iid, db=db).get("sequence_paused")
    out["pause"] = {"at": paused["at"], "state": "done", "error": None} if paused else None
    return out


def _facts(iid: str, *, db, now, fetch) -> dict:
    inst = _inst(iid, db)
    raw = store.instruments.get(iid, db=db) or {}
    settings = inst["settings"]
    block, seen = cs_store.agent_cs.get(iid, db=db)
    seen_dt = parse_iso(seen)
    stats = cs_store.timeline.stats(iid, db=db)
    specs = qc_check.limits(iid, db=db, now=now, fetch=fetch)
    qc_cf = next(iter(specs.targets), None) if specs else None
    tests = list(specs.targets[qc_cf]) if qc_cf else []
    trial_until = parse_iso(inst.get("trial_until"))
    return {
        "bridge_enabled": bool(settings.get("bridge_enabled")),
        "block": block,
        "block_age_s": (now - seen_dt).total_seconds() if seen_dt else None,
        "inst_name": cs_status.cs_name(inst),           # what a go sends (Contract note 10)
        "cs_inst_name": (block or {}).get("inst_name"),
        "timeline_starts": stats.get("runs_started", 0),
        "timeline_ends": stats.get("runs_ended", 0),
        "timeline_days": stats.get("days", 0),
        "settings_complete": bool(raw.get("cs_settings")) and bool(settings.get("cal_name"))
        and bool(settings.get("default_method")),
        "lem_uid": inst.get("lem_machine_uid"),
        "qc_name": specs.names.get(qc_cf) if qc_cf else None,
        "targets": tests,
        "pairing": qc_check.pairing(iid, db=db, now=now, fetch=fetch) if specs else [],
        "ever_matched": qc_check.ever_matched(iid, tests, db=db),
        "alerts_ready": alerts.ready(db=db),
        "ticks": cs_store.checklist.get(iid, db=db),
        "consent": block.get("control_enabled") if block else None,
        "trial": ({"until": inst["trial_until"], "by": inst.get("trial_by")}
                  if trial_until is not None and trial_until > now else None),
        "tries": _tries(iid, db),
        "control_enabled": bool(inst.get("control_enabled")),
    }


def _checklist(iid: str, *, db, now, fetch) -> dict:
    f = _facts(iid, db=db, now=now, fetch=fetch)
    items = run_setup_rules.items(f)
    return {"instrument_id": iid, "items": items, "done": sum(1 for i in items if i["done"]),
            "total": len(run_setup_rules.ITEMS), "trial": f["trial"],
            "trial_allowed": run_setup_rules.trial_allowed(items),
            "control_enabled": f["control_enabled"], "settings": _inst(iid, db)["settings"]}


def checklist(iid: str, *, db=None, now=None) -> dict:
    """``GET /api/instruments/<id>/run-setup`` (may fetch LEM for item 5)."""
    return _checklist(iid, db=_db(db), now=utc_now(now), fetch=None)


def control_ok(iid: str, *, db=None, now=None) -> tuple:
    """``(ok, first failing item)`` for the gate's row 2; never fetches."""
    f = _facts(iid, db=_db(db), now=utc_now(now), fetch=False)
    return run_setup_rules.control_gate(run_setup_rules.items(f), f["control_enabled"])


def tick_item(iid: str, item: Any, *, done: Any, by: str, db=None) -> dict:
    if isinstance(item, bool) or item not in TICKABLE:
        raise BadRequest("Only items 7 and 9 are ticked by a person.")
    if not isinstance(done, bool):
        raise BadRequest("done must be true or false")
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            _inst(iid, conn)
            cs_store.checklist.set(iid, item, done=done, by=by if done else None, at=iso(now),
                                   db=conn)
            store.instrument_events.add(conn, iid, "cs_setup_ticked", by=by,
                                        detail={"item": item, "done": done})
    live.publish("instrument", {"instrument_id": iid})
    return _checklist(iid, db=db, now=now, fetch=False)


def trial(iid: str, *, confirm: Any, end: bool, by: str, db=None, now=None) -> dict:
    """Open (typed GC name, items 1-8 done) or end the 60-minute supervised trial."""
    db = _db(db)
    now = utc_now(now)
    inst = _inst(iid, db)
    name = inst.get("name") or iid
    if end:
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cs_store.cs_instrument.set_trial(iid, None, None, db=conn)
                store.instrument_events.add(conn, iid, "cs_trial", by=by, detail={"ended": True})
    else:
        if not isinstance(confirm, str) or confirm.strip().casefold() != name.casefold():
            raise Refused("confirm", f"Type the GC's name ({name}) to start the trial.")
        if not _checklist(iid, db=db, now=now, fetch=False)["trial_allowed"]:
            raise Refused("trial-not-allowed", "The trial needs run setup items 1-8 done first.")
        until = iso(now + timedelta(minutes=TRIAL_MINUTES))
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cs_store.cs_instrument.set_trial(iid, until, by, db=conn)
                store.instrument_events.add(conn, iid, "cs_trial", by=by, detail={"until": until})
    log.warning("run setup trial on %s %s by %s", iid, "ended" if end else "opened", by)
    live.publish("instrument", {"instrument_id": iid})
    return _checklist(iid, db=db, now=now, fetch=False)


def save_settings(iid: str, body: Any, *, by: str, db=None) -> dict:
    """``POST /api/admin/instruments/<id>/chemstation/settings``: ``settings``
    (merged into the saved ones, ``cs_settings.clean``) and ``control_enabled``
    (on only when items 1-9 are done; off always)."""
    if not isinstance(body, dict):
        raise BadRequest("expected a JSON object")
    unknown = set(body) - ALLOWED
    if unknown:
        raise BadRequest(f"unknown fields: {', '.join(sorted(unknown))}")
    db = _db(db)
    now = utc_now()
    inst = _inst(iid, db)
    if "control_enabled" in body and not isinstance(body["control_enabled"], bool):
        raise BadRequest("control_enabled must be true or false")
    if "settings" in body and not isinstance(body["settings"], dict):
        raise BadRequest("settings must be an object")
    with store.connection(db) as conn:
        with store.write_txn(conn):
            if "settings" in body:
                clean = cs_settings.clean(body["settings"], base=inst["settings"])
                cs_store.cs_instrument.set_settings(iid, clean, db=conn)
                store.instrument_events.add(conn, iid, "cs_settings_saved", by=by,
                                            detail={"keys": sorted(body["settings"])})
            if "control_enabled" in body:
                on = body["control_enabled"]
                if on and not inst["control_enabled"]:
                    items = run_setup_rules.items(_facts(iid, db=conn, now=now, fetch=False))
                    missing = [i["item"] for i in items
                               if i["item"] in SWITCH_ITEMS and not i["done"]]
                    if missing:
                        raise Refused("checklist", f"Finish run setup items 1-9 first "
                                                   f"(item {missing[0]} isn't done).")
                if on != bool(inst["control_enabled"]):
                    cs_store.cs_instrument.set_control(iid, on, db=conn)
                    store.instrument_events.add(conn, iid, "cs_control_changed", by=by,
                                                detail={"on": on})
    log.warning("ChemStation settings of %s saved by %s", iid, by)
    live.publish("instrument", {"instrument_id": iid})
    out = _checklist(iid, db=db, now=now, fetch=False)
    return {"settings": out["settings"], "control_enabled": out["control_enabled"],
            "checklist": out}
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_run_setup.py -q`
Expected: PASS. If `test_ready_passes_the_control_items_for_real` fails, print `run_setup.checklist("gc2", ...)["items"]` and compare each failing item with `run_setup_rules.items`' rule: the fix belongs in `CsHub.ready()` (what lane R's e2e must seed too), never in the rules.

- [ ] **Step 5: Commit**

```bash
git add run_setup.py tests/chemstation/test_run_setup.py
git commit -m "v9 H: run setup checklist, control_ok (no fetch), ticks, trial, settings and switch

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H11: `sequences`: drafts, the checks, `gate_facts` and `view`

**Files:**
- Create: `sequences.py`
- Test: `tests/chemstation/test_sequences_draft.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §7 drafts: one per GC, vials assigned (typed vials pinned), the checks
(no side effects), view of a draft and of an active sequence."""
from __future__ import annotations

import pytest

from lane_h_helpers import METHOD, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

ROWS = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
        {"name": "26-1183", "kind": "sample"}, {"name": "26-1184", "kind": "sample", "vial": 7}]


def test_refused_is_the_shared_class():
    assert sequences.Refused is cs_status.Refused


def test_save_draft_assigns_vials(cshub):
    cshub.save_settings()
    v = sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert v["sequence"]["state"] == "draft" and v["sequence"]["method"] == METHOD
    assert [(r["name"], r["vial"], r["vial_pinned"]) for r in v["runs"]] == [
        ("Blank", 1, 0), ("AF26", 2, 0), ("26-1183", 3, 0), ("26-1184", 7, 1)]
    assert v["gate"] is None and v["eta"]["finish_at"]
    assert v["rack"] == {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100}


def test_one_draft_per_gc_replaced_on_save(cshub):
    a = sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    b = sequences.save_draft("gc2", runs=ROWS[:2], method=None, by="Ryan", db=cshub.db)
    assert a["sequence"]["id"] == b["sequence"]["id"] and len(b["runs"]) == 2
    assert b["sequence"]["method"] is None


@pytest.mark.parametrize("runs", [
    "Blank", [{"name": "x", "kind": "customer"}], [{"name": "x", "kind": "sample", "vial": "3"}],
    [{"name": 5, "kind": "sample"}], [{"name": "x" * 101, "kind": "sample"}],
    [{"name": "x", "kind": "sample", "vial": True}], ["x"],
    [{"name": f"S{i}", "kind": "sample"} for i in range(201)]])
def test_bad_rows_are_400(cshub, runs):
    with pytest.raises(cs_status.BadRequest):
        sequences.save_draft("gc2", runs=runs, method=METHOD, by="t", db=cshub.db)


def test_unknown_instrument_is_404(cshub):
    with pytest.raises(cs_status.NotFound):
        sequences.save_draft("nope", runs=ROWS, method=METHOD, by="t", db=cshub.db)


def test_discard(cshub):
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="t", db=cshub.db)
    sequences.discard_draft("gc2", by="t", db=cshub.db)
    assert cs_store.sequences.draft_for("gc2", db=cshub.db) is None
    with pytest.raises(cs_status.NotFound):
        sequences.discard_draft("gc2", by="t", db=cshub.db)


def test_check_has_no_side_effects_and_names_problems(cshub):
    out = sequences.check("gc2", runs=ROWS, method=METHOD, db=cshub.db)
    assert out["ok"] is False and out["errors"]                    # no inventory yet
    assert cs_store.sequences.draft_for("gc2", db=cshub.db) is None
    cs_store.inventory.replace("gc2", [METHOD], seen_at="2026-12-01T00:00:00+00:00", db=cshub.db)
    out = sequences.check("gc2", runs=ROWS, method=METHOD, db=cshub.db)
    assert out["ok"] is True and out["method"] == METHOD and out["tray_size"] == 100
    clash = sequences.check("gc2", runs=ROWS + [{"name": "26-1185", "kind": "sample", "vial": 7}],
                            method=METHOD, db=cshub.db)
    assert clash["ok"] is False


def test_check_notes_a_lab_id_already_run(cshub):
    cs_store.inventory.replace("gc2", [METHOD], seen_at="2026-12-01T00:00:00+00:00", db=cshub.db)
    cshub.final_sample("gc1", "26-1183", "2026-11-30 10:00:00")
    out = sequences.check("gc2", runs=ROWS, method=METHOD, db=cshub.db)
    assert out["ok"] is True and "Ran on" in str(out["notes"])


def test_the_method_defaults_to_the_settings(cshub):
    cshub.save_settings()
    cs_store.inventory.replace("gc2", [METHOD], seen_at="2026-12-01T00:00:00+00:00", db=cshub.db)
    assert sequences.check("gc2", runs=ROWS, method=None, db=cshub.db)["method"] == METHOD


def test_view_of_an_active_sequence_has_the_gate(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS[:3])
    v = sequences.view(seq_id, db=cshub.db, now=utcnow())
    assert v["gate"]["decision"] == "go" and v["gate"]["reason"] == "go"
    assert v["gate"]["run_id"] == v["runs"][0]["id"]
    assert v["runs"][1]["verdict"] is None and v["eta"] is not None
    assert cs_store.runs.get(v["runs"][0]["id"], db=cshub.db)["state"] == "waiting"   # read-only


def test_view_unknown_is_404(cshub):
    with pytest.raises(cs_status.NotFound):
        sequences.view(999999, db=cshub.db)
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_draft.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'sequences'`.

- [ ] **Step 3: Write `sequences.py`** (start, `/next`, reports and edits are added by H12–H16)

```python
"""sequences.py: sequences and runs on a GC (v9; spec §7, §10, §18, D17; contract §6).

The hub decides, the agent acts. Every change to a sequence or its runs is
one ``store.write_txn``. ``next_for_agent`` reads the facts, asks
``gate.decide`` and marks the go run ``starting`` (attempt + 1, data file)
together with its lease in that same transaction. Alerts go out only after
the commit, through ``cs_status.alert``. ``view`` is read-only."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Optional

import admin_auth
import cs_control
import cs_rules
import cs_status
import cs_store
import eta
import gate
import live
import run_setup
import sequence_rules
import store
from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now  # noqa: F401 (contract: sequences.Refused)

log = logging.getLogger("sequences")

AUTO_BY = "ChemStation"
HUB_BY = "hub"
PROBLEM_STATES = ("failed", "refused", "unknown")
IN_FLIGHT = ("starting", "running")
NAME_MAX = 100
METHOD_MAX = 64


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _inst(iid: str, conn) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=conn)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return inst


def _name(inst: dict) -> str:
    return inst.get("name") or inst["id"]


def _seq(seq_id: Any, conn) -> dict:
    seq = cs_store.sequences.get(seq_id, db=conn) if isinstance(seq_id, int) else None
    if seq is None:
        raise NotFound(f"unknown sequence {seq_id}")
    return seq


def _published(iid: str) -> None:
    live.publish("sequence", {"instrument_id": iid})


def _agent_live(conn, iid: str, now: datetime) -> bool:
    row = conn.execute("SELECT last_seen FROM agents WHERE instrument_id=?", (iid,)).fetchone()
    return live.agent_liveness(row[0] if row else None, now.timestamp())[0]


# ── drafts and checks ───────────────────────────────────────────────────────

def _clean_rows(runs: Any) -> list:
    if not isinstance(runs, list):
        raise BadRequest("runs must be a list")
    if len(runs) > sequence_rules.MAX_RUNS:
        raise BadRequest(f"a sequence holds at most {sequence_rules.MAX_RUNS} runs")
    out = []
    for i, r in enumerate(runs, start=1):
        if not isinstance(r, dict):
            raise BadRequest(f"run {i} must be an object")
        name, kind, vial = r.get("name"), r.get("kind", "sample"), r.get("vial")
        if not isinstance(name, str) or len(name) > NAME_MAX:
            raise BadRequest(f"run {i}: name must be text of at most {NAME_MAX} characters")
        if kind not in sequence_rules.RUN_KINDS:
            raise BadRequest(f"run {i}: kind must be one of {', '.join(sequence_rules.RUN_KINDS)}")
        if vial is not None and (isinstance(vial, bool) or not isinstance(vial, int)):
            raise BadRequest(f"run {i}: vial must be a whole number or empty")
        out.append({"name": name.strip(), "kind": kind, "vial": vial})
    return out


def _clean_method(method: Any) -> Optional[str]:
    if method in (None, ""):
        return None
    if not isinstance(method, str) or len(method) > METHOD_MAX:
        raise BadRequest("method must be a method name such as SIMDISTB.M")
    return method.strip()


def _draft_row(r: dict, v: dict) -> dict:
    return {"name": r["name"], "kind": r["kind"], "vial": v["vial"],
            "vial_pinned": 1 if v["pinned"] else 0, "method": None, "batch_id": None,
            "added_in_qc_only": 0, "note": None}


def save_draft(iid: str, *, runs: Any, method: Any, by: str, db=None) -> dict:
    """Save the GC's one draft (created on first save); vials by
    ``sequence_rules.assign_vials`` (a typed vial is pinned)."""
    rows = _clean_rows(runs)
    method = _clean_method(method)
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _inst(iid, conn)
            vials = sequence_rules.assign_vials(rows, inst["settings"])
            draft = cs_store.sequences.draft_for(iid, db=conn)
            if draft is None:
                seq_id = cs_store.sequences.create(iid, state="draft", by=by, method=method,
                                                   at=iso(now), db=conn)
            else:
                seq_id = draft["id"]
                cs_store.sequences.update(seq_id, method=method, pause_reason=None, db=conn)
            cs_store.runs.replace_all(seq_id, [_draft_row(r, v) for r, v in zip(rows, vials)],
                                      db=conn)
    _published(iid)
    return view(seq_id, db=db, now=now)


def discard_draft(iid: str, *, by: str, db=None) -> None:
    db = _db(db)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            _inst(iid, conn)
            draft = cs_store.sequences.draft_for(iid, db=conn)
            if draft is None:
                raise NotFound("there is no draft to discard")
            cs_store.sequences.delete_draft(draft["id"], db=conn)
    log.info("draft %s of %s discarded by %s", draft["id"], iid, by)
    _published(iid)


def already_run(conn, names: list) -> dict:
    """``{lab id: "Ran on GC-1 2026-11-30"}`` for names with a final run in the hub
    (``check_runs`` adds " · run again?")."""
    titles = {r["id"]: r.get("name") or r["id"] for r in store.instruments.list(db=conn)}
    out: dict = {}
    for name in dict.fromkeys(n for n in names if n):
        for s in store.samples.with_lab_id(name, nocase=True, db=conn):
            if s["status"] == "final":
                out[name] = (f"Ran on {titles.get(s['instrument_id'], s['instrument_id'])} "
                             f"{str(s['injection_dt'])[:10]}")
                break
    return out


def _check(conn, inst: dict, rows: list, method: Optional[str]) -> dict:
    settings = inst["settings"]
    method = method or settings.get("default_method")
    inventory = cs_store.inventory.names(inst["id"], db=conn)
    already = already_run(conn, [r["name"] for r in rows if r["kind"] == "sample"])
    out = sequence_rules.check_runs(rows, settings, inventory, method, already)
    return dict(out, method=method, tray_size=settings["tray_size"], inventory_size=len(inventory))


def check(iid: str, *, runs: Any, method: Any, db=None) -> dict:
    """``POST /api/sequences/check``: ``sequence_rules.check_runs`` plus context; no writes."""
    rows = _clean_rows(runs)
    method = _clean_method(method)
    with store.connection(_db(db)) as conn:
        return _check(conn, _inst(iid, conn), rows, method)


# ── the gate's facts ────────────────────────────────────────────────────────

def _run_fact(r: dict, conn) -> gate.RunFact:
    verdict = None
    if r["kind"] == "qc":
        v = cs_store.verdicts.first_for_run(r["id"], db=conn)
        verdict = v["outcome"] if v else None
    return gate.RunFact(id=r["id"], position=r["position"], kind=r["kind"], state=r["state"],
                        vial=r["vial"], resolution=r.get("resolution"), verdict=verdict,
                        ended_at=parse_iso(r.get("ended_at")))


def gate_facts(iid: str, seq: dict, run_rows: list, *, db, now) -> gate.GateFacts:
    """Everything ``gate.decide`` reads, from ``db`` (inside the caller's
    transaction for ``/next``); never fetches LEM (``run_setup.control_ok``)."""
    inst = _inst(iid, db)
    settings = inst["settings"]
    ok, item = run_setup.control_ok(iid, db=db, now=now)
    trial_until = parse_iso(inst.get("trial_until"))
    since_local = cs_status.to_local(inst["qc_only_ended_at"]) if inst.get("qc_only_ended_at") else None
    latest = cs_store.verdicts.latest_first(iid, since_local=since_local, db=db)
    return gate.GateFacts(
        seq_state=seq["state"], runs=tuple(_run_fact(r, db) for r in run_rows), control_ok=ok,
        control_item=item, trial_open=bool(trial_until is not None and now < trial_until),
        blank_vial=settings["blank_vial"], qc_only=inst.get("qc_only") is not None,
        latest_first_verdict=(latest or {}).get("outcome"),
        verdict_minutes=settings["verdict_minutes"], now=now)


# ── the view ────────────────────────────────────────────────────────────────

def _verdict_view(v: Optional[dict]) -> Optional[dict]:
    if not v:
        return None
    return {"id": v["id"], "outcome": v["outcome"], "reason": v.get("reason"),
            "cuts": v.get("cuts"), "at": v.get("at"), "revision": v.get("revision")}


def _gate_view(conn, iid: str, seq: dict, run_rows: list, now: datetime) -> Optional[dict]:
    if seq["state"] in cs_store.ACTIVE:
        d = gate.decide(gate_facts(iid, seq, run_rows, db=conn, now=now))
        return {"decision": d.decision, "reason": d.reason, "run_id": d.run_id, "item": d.item,
                "late": d.late}
    if seq["state"] in ("finished", "cancelled"):
        return {"decision": "stop", "reason": "stopped", "run_id": None, "item": None,
                "late": False}
    return None


def _sequence_gaps(conn, iid: str, method: Optional[str]) -> list:
    """Start-to-start minutes of consecutive runs of this GC and method in a
    sequence, newest first, at most 20 (spec §13)."""
    gaps: list = []
    seqs = sorted(cs_store.sequences.list_for(iid, states=None, limit=20, db=conn),
                  key=lambda s: s["id"], reverse=True)
    for s in seqs:
        starts = sorted(t for t in (parse_iso(r.get("started_at"))
                                    for r in cs_store.runs.list_for(s["id"], db=conn)
                                    if r["state"] != "removed"
                                    and (r.get("method") or s.get("method")) == method)
                        if t is not None)
        gaps += [(b - a).total_seconds() / 60 for a, b in reversed(list(zip(starts, starts[1:])))]
        if len(gaps) >= 20:
            break
    return gaps[:20]


def _day_gaps(conn, iid: str) -> list:
    """Minutes between consecutive injections of this GC on the same day."""
    times = []
    for (text,) in conn.execute("SELECT injection_dt FROM samples WHERE instrument_id=? "
                                "ORDER BY injection_dt DESC LIMIT 200", (iid,)).fetchall():
        try:
            times.append(datetime.fromisoformat(text))
        except (TypeError, ValueError):
            continue
    times.sort()
    return [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:])
            if a.date() == b.date() and b > a]


def _held_since(hold: Optional[str], seq: dict, inst: dict, run_rows: list) -> Optional[datetime]:
    if hold == "paused":
        return parse_iso(seq.get("paused_at"))
    if hold == "qc-only":
        return parse_iso((inst.get("qc_only") or {}).get("since"))
    if hold == "needs-a-person":
        ends = [parse_iso(r.get("ended_at")) for r in run_rows
                if r["state"] in PROBLEM_STATES and r.get("resolution") is None]
        ends = [e for e in ends if e is not None]
        return max(ends) if ends else None
    return None


def _eta(conn, inst: dict, seq: dict, run_rows: list, gate_out: Optional[dict],
         now: datetime) -> Optional[dict]:
    if seq["state"] in ("finished", "cancelled"):
        return None
    method = seq.get("method") or inst["settings"].get("default_method")
    cycle = eta.cycle_minutes(_sequence_gaps(conn, inst["id"], method), _day_gaps(conn, inst["id"]))
    current = next((r for r in run_rows if r["state"] in IN_FLIGHT), None)
    waiting = [r for r in run_rows if r["state"] == "waiting"]
    hold = None
    if (gate_out and gate_out["decision"] == "hold"
            and gate_out["reason"] in ("paused", "qc-only", "needs-a-person")):
        hold = gate_out["reason"]
    return eta.estimate(now, current_started_at=parse_iso(current["started_at"]) if current else None,
                        current_cycle_min=cycle if current else None,
                        waiting_cycles_min=[cycle] * len(waiting), hold_reason=hold,
                        held_since=_held_since(hold, seq, inst, run_rows))


def view(seq_id: int, *, db=None, now=None) -> dict:
    """``GET /api/sequences/<id>``: the sequence, its runs (with first
    verdicts), the gate's answer now, the ETA and the rack's reserved vials."""
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        seq = _seq(seq_id, conn)
        inst = _inst(seq["instrument_id"], conn)
        run_rows = cs_store.runs.list_for(seq_id, db=conn)
        runs_out = []
        for r in run_rows:
            v = cs_store.verdicts.first_for_run(r["id"], db=conn) if r["kind"] == "qc" else None
            runs_out.append(dict(r, verdict=_verdict_view(v)))
        gate_out = _gate_view(conn, inst["id"], seq, run_rows, now)
        estimate = _eta(conn, inst, seq, run_rows, gate_out, now)
    s = inst["settings"]
    return {"sequence": dict(seq, instrument_name=_name(inst)), "runs": runs_out, "gate": gate_out,
            "eta": estimate, "rack": {"tray_size": s["tray_size"], "blank_vial": s["blank_vial"],
                                      "qc_vial": s["qc_vial"], "cal_vial": s["cal_vial"]}}
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_draft.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences.py tests/chemstation/test_sequences_draft.py
git commit -m "v9 H: sequences drafts, checks, gate facts and view

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H12: `sequences.start`

**Files:**
- Modify: `sequences.py`
- Test: `tests/chemstation/test_sequences_start.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §7 lifecycle: Start runs the checks again and is refused (409 with a
reason) when the first run would be held for anything but waiting-qc, the
agent is silent, ChemStation isn't answering or the GC is busy; otherwise
draft -> starting, a wake request, an event and (after the commit) an alert."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, METHOD, cshub, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
        {"name": "26-1183", "kind": "sample"}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append((event, facts)))
    return seen


def _refusal(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())
    return exc.value.reason


def test_no_draft(cshub):
    assert _refusal(cshub) == "no-draft"


def test_start(cshub, alerts_seen):
    cshub.ready()
    d = sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    v = sequences.start("gc2", by="Ryan (10.0.0.5)", db=cshub.db, now=utcnow())
    assert v["sequence"]["id"] == d["sequence"]["id"] and v["sequence"]["state"] == "starting"
    assert v["sequence"]["started_at"] and v["sequence"]["first_ask_at"] is None
    assert [r["vial"] for r in v["runs"]] == [1, 2, 3]
    assert [r["method"] for r in v["runs"]] == [METHOD] * 3
    reqs = cs_store.requests.list_for("gc2", db=cshub.db)
    assert [r["op"] for r in reqs] == ["wake"] and reqs[0]["state"] == "pending"
    kinds = [e["kind"] for e in store.instrument_events.list("gc2", db=cshub.db)]
    assert "sequence_started" in kinds
    assert alerts_seen[0][0] == "sequence-started" and alerts_seen[0][1]["runs"] == 3


def test_one_active_sequence_per_gc(cshub):
    cshub.ready()
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "busy"


def test_failed_checks(cshub):
    cshub.ready()
    cs_store.inventory.replace("gc2", ["OTHER.M"], seen_at=store.now_iso(), db=cshub.db)
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "check"


def test_agent_offline(cshub):
    cshub.ready()
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=10)),))
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "agent-offline"


@pytest.mark.parametrize("block,reason", [(dict(OK_BLOCK, bridge="no-chemstation"), "bridge"),
                                          (dict(OK_BLOCK, method_on=1), "gc-busy"),
                                          (dict(OK_BLOCK, sequence_on=1), "gc-busy")])
def test_chemstation_not_ready(cshub, block, reason):
    cshub.ready()
    cshub.heartbeat(block=block)
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == reason


def test_control_off(cshub):
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "control-off"


def test_qc_only_with_a_sample_first(cshub):
    cshub.ready()
    cs_store.cs_instrument.start_qc_only("gc2", by="t", reason="test", at=store.now_iso(), db=cshub.db)
    sequences.save_draft("gc2", runs=[{"name": "26-1183", "kind": "sample"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "qc-only"


def test_the_trial_lets_a_blank_through(cshub):
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    cs_store.cs_instrument.set_trial("gc2", store._ts(utcnow() + timedelta(minutes=30)), "Ryan",
                                     db=cshub.db)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    assert sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())["sequence"]["state"] == "starting"
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_start.py -q`
Expected: FAIL with `AttributeError: module 'sequences' has no attribute 'start'`.

- [ ] **Step 3: Implement** (append to `sequences.py`)

```python
# ── start ───────────────────────────────────────────────────────────────────

HOLD_TEXT = {
    "control-off": "Remote control is off for {name}{item}.",
    "qc-only": "{name} is in QC only: a customer sample can't run next.",
    "paused": "The sequence on {name} is paused.",
    "run-in-progress": "A run is in progress on {name}.",
    "needs-a-person": "A run on {name} needs a person.",
    "no-limits": "LEM's limits for the QC are missing.",
    "nothing-to-run": "There is nothing to run.",
}


def _hold_message(d, name: str) -> str:
    item = f" (run setup item {d.item})" if d.item else ""
    return HOLD_TEXT.get(d.reason, "{name} can't start now.").format(name=name, item=item)


def _start_refusal(conn, inst: dict, seq: dict, run_rows: list, now: datetime) -> None:
    """Raise ``Refused`` when the sequence must not start now (spec §7)."""
    iid, name = inst["id"], _name(inst)
    if not _agent_live(conn, iid, now):
        raise Refused("agent-offline", f"{name}'s PC hasn't checked in for over 90 seconds; "
                                       f"start the sequence when its agent is running.")
    block, _seen = cs_store.agent_cs.get(iid, db=conn)
    if not block or block.get("bridge") != "ok":
        raise Refused("bridge", f"ChemStation isn't answering on {name} "
                                f"({(block or {}).get('bridge') or 'no status yet'}).")
    if block.get("method_on") == 1 or block.get("sequence_on") == 1:
        raise Refused("gc-busy", f"{name} is busy: a run or a ChemStation sequence is in progress.")
    d = gate.decide(gate_facts(iid, dict(seq, state="running"), run_rows, db=conn, now=now))
    if d.decision != "go" and d.reason != "waiting-qc":
        raise Refused(d.reason, _hold_message(d, name))


def wake_agent(iid: str, by: str, db) -> None:
    try:
        cs_control.issue(iid, "wake", {}, by=by, db=db)
    except Exception:  # noqa: BLE001 - the agent also finds it in its next heartbeat
        log.exception("sequences: wake request for %s failed", iid)


def _finish_text(v: dict) -> Optional[str]:
    finish = parse_iso((v.get("eta") or {}).get("finish_at"))
    return finish.astimezone().strftime("%H:%M") if finish else None


def start(iid: str, *, by: str, db=None, now=None) -> dict:
    """The draft becomes ``starting`` and the agent gets a ``wake``; the
    agent's first ``/next`` makes it ``running`` (2 minutes, else back to the
    draft: ``tick``). Refused (409) as ``_start_refusal`` says."""
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _inst(iid, conn)
            draft = cs_store.sequences.draft_for(iid, db=conn)
            if draft is None:
                raise Refused("no-draft", f"{_name(inst)} has no draft to start.")
            if cs_store.sequences.active_for(iid, db=conn) is not None:
                raise Refused("busy", f"Another sequence is already starting, running or paused "
                                      f"on {_name(inst)}.")
            run_rows = cs_store.runs.list_for(draft["id"], db=conn)
            rows = [{"name": r["name"], "kind": r["kind"],
                     "vial": r["vial"] if r["vial_pinned"] else None} for r in run_rows]
            checked = _check(conn, inst, rows, draft.get("method"))
            if not checked["ok"]:
                raise Refused("check", checked["errors"][0]["message"])
            _start_refusal(conn, inst, draft, run_rows, now)
            for r, v in zip(run_rows, checked["vials"]):
                cs_store.runs.update(r["id"], vial=v["vial"], vial_pinned=1 if v["pinned"] else 0,
                                     method=checked["method"], db=conn)
            cs_store.sequences.update(draft["id"], state="starting", started_at=iso(now),
                                      method=checked["method"], pause_reason=None,
                                      first_ask_at=None, db=conn)
            store.instrument_events.add(conn, iid, "sequence_started", by=by, detail={
                "sequence_id": draft["id"], "runs": len(run_rows)})
    log.info("sequence %s on %s started by %s (%d runs)", draft["id"], iid, by, len(run_rows))
    wake_agent(iid, by, db)
    v = view(draft["id"], db=db, now=now)
    cs_status.alert(iid, "sequence-started", {"instrument": _name(inst), "runs": len(run_rows),
                                              "finish": _finish_text(v)}, db=db, now=now)
    cs_status.note_live(iid, sequence_id=draft["id"], gate_reason=(v["gate"] or {}).get("reason"))
    _published(iid)
    return v
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_start.py tests/chemstation/test_sequences_draft.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences.py tests/chemstation/test_sequences_start.py
git commit -m "v9 H: sequences.start with the spec §7 refusals and a wake request

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H13: `sequences.next_for_agent` (the gate, one go at a time)

**Files:**
- Modify: `sequences.py`
- Test: `tests/chemstation/test_sequences_next.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §5, §10, contract §5 /next: the first ask makes the sequence running;
a go marks the run starting with attempt + 1 and its data file in the same
transaction; two concurrent asks never both get a go; a restarted ask pauses;
draft/cancelled/finished stop; a lost go is re-sent; a bad run is refused."""
from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _ask(cshub, seq_id, *, iid="gc2", restarted=False, status=None, now=None):
    return sequences.next_for_agent(iid, seq_id, restarted=restarted, status=status, db=cshub.db,
                                    now=now or utcnow())


def test_unknown_or_foreign_sequence_is_404(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    assert _ask(cshub, 999999)[0] == 404
    assert _ask(cshub, seq_id, iid="gc1")[0] == 404


def test_the_first_ask_goes_and_marks_the_run(cshub):
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS, state="starting", first_ask=False)
    code, body = _ask(cshub, seq_id)
    assert code == 200 and body["decision"] == "go" and body["reason"] == "go"
    assert body["run"] == {"id": blank, "vial": 1, "name": "Blank", "kind": "blank",
                           "method": "SIMDISTB.M", "data_file": f"GC2_R{blank:06d}",
                           "instrument_name": "GC-2"}
    run = cs_store.runs.get(blank, db=cshub.db)
    assert run["state"] == "starting" and run["attempt"] == 1 and run["data_file"] == f"GC2_R{blank:06d}"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "running" and seq["first_ask_at"]


def test_a_run_in_flight_holds(cshub):
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id)
    code, body = _ask(cshub, seq_id, status=dict(OK_BLOCK, run={"id": blank, "state": "starting"}))
    assert (body["decision"], body["reason"], body["run"]) == ("hold", "run-in-progress", None)


def test_a_lost_go_is_sent_again_after_15_seconds(cshub):
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS)
    t = utcnow()
    first = _ask(cshub, seq_id, now=t)[1]
    soon = _ask(cshub, seq_id, status=OK_BLOCK, now=t + timedelta(seconds=5))[1]
    assert soon["reason"] == "run-in-progress"
    again = _ask(cshub, seq_id, status=OK_BLOCK, now=t + timedelta(seconds=20))[1]
    assert again["decision"] == "go" and again["run"] == first["run"]
    assert cs_store.runs.get(blank, db=cshub.db)["attempt"] == 1


def test_two_concurrent_asks_never_both_go(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    barrier, out = threading.Barrier(2), []

    def ask():
        barrier.wait()
        out.append(_ask(cshub, seq_id)[1]["decision"])
    threads = [threading.Thread(target=ask) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(out) == ["go", "hold"]


def test_a_restarted_ask_pauses_and_alerts(cshub, alerts_seen):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    code, body = _ask(cshub, seq_id, restarted=True)
    assert (body["decision"], body["reason"]) == ("hold", "paused")
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "restarted"
    assert alerts_seen[0][0] == "agent-restarted"


def test_restarted_on_the_very_first_ask_does_not_pause(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS, state="starting", first_ask=False)
    assert _ask(cshub, seq_id, restarted=True)[1]["decision"] == "go"


def test_draft_and_cancelled_stop(cshub):
    cshub.ready()
    draft_id, _ = make_sequence(cshub.db, ROWS, state="draft")
    assert _ask(cshub, draft_id)[1]["decision"] == "stop"
    seq_id, _ = make_sequence(cshub.db, ROWS[:1], iid="gc2", state="cancelled")
    assert _ask(cshub, seq_id)[1] == {"decision": "stop", "reason": "stopped", "run": None,
                                      "item": None, "lease": [], "lease_expires_at": None}


def test_nothing_left_finishes(cshub, alerts_seen):
    cshub.ready()
    seq_id, (blank,) = make_sequence(cshub.db, ROWS[:1])
    cs_store.runs.update(blank, state="ended", attempt=1, data_file="GC2_R000001", db=cshub.db)
    assert _ask(cshub, seq_id)[1]["decision"] == "stop"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    assert alerts_seen[-1][0] == "sequence-finished"


def test_the_go_sends_chemstations_own_name(cshub):
    cshub.ready()
    cshub.save_settings("gc2", cs_inst_name="Instrument 2")
    cshub.heartbeat(block=dict(OK_BLOCK, inst_name="Instrument 2"))
    seq_id, _ = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id)[1]
    assert body["decision"] == "go" and body["run"]["instrument_name"] == "Instrument 2"


def test_control_off_holds_with_the_item(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, control_enabled=False))
    seq_id, _ = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id)[1]
    assert (body["decision"], body["reason"], body["item"]) == ("hold", "control-off", 8)


def test_a_run_the_hub_cannot_send_is_refused(cshub, alerts_seen):
    cshub.ready()
    seq_id, (bad,) = make_sequence(cshub.db, [{"name": "bad'name", "kind": "test", "vial": 5}])
    body = _ask(cshub, seq_id)[1]
    assert (body["decision"], body["reason"]) == ("hold", "needs-a-person")
    assert cs_store.runs.get(bad, db=cshub.db)["state"] == "refused"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    assert alerts_seen[0][0] == "sequence-paused"


def test_the_status_block_is_recorded(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id, status=dict(OK_BLOCK, acq_status="PRERUN"))
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0]["acq_status"] == "PRERUN"
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_next.py -q`
Expected: FAIL with `AttributeError: module 'sequences' has no attribute 'next_for_agent'`.

- [ ] **Step 3: Implement** (append to `sequences.py`)

```python
# ── pausing primitives (inside a transaction) ───────────────────────────────

def _pause_in(conn, seq: dict, *, by: str, reason: str, now: datetime) -> dict:
    if seq["state"] not in cs_store.ACTIVE:
        raise Refused("not-active", "Only a starting, running or paused sequence can be paused.")
    if seq["state"] != "paused":
        cs_store.sequences.update(seq["id"], state="paused", paused_at=iso(now), paused_by=by,
                                  pause_reason=reason, db=conn)
        store.instrument_events.add(conn, seq["instrument_id"], "sequence_paused", by=by,
                                    detail={"sequence_id": seq["id"], "reason": reason})
    return cs_store.sequences.get(seq["id"], db=conn)


def _auto_pause(conn, seq: dict, reason: str, now: datetime, *, by: str = AUTO_BY) -> bool:
    """Pause a starting/running sequence for a problem; False when it was not
    running (already paused, finished, cancelled)."""
    seq = cs_store.sequences.get(seq["id"], db=conn)
    if seq is None or seq["state"] not in IN_FLIGHT:
        return False
    _pause_in(conn, seq, by=by, reason=reason, now=now)
    return True


def current_vial(conn, seq: dict) -> Optional[int]:
    """The vial of the run starting or running, else of the next waiting run."""
    rows = cs_store.runs.list_for(seq["id"], db=conn)
    run = (next((r for r in rows if r["state"] in IN_FLIGHT), None)
           or next((r for r in rows if r["state"] == "waiting"), None))
    return run["vial"] if run else None


def _ran_count(rows: list) -> int:
    return sum(1 for r in rows if r["state"] == "ended")


def _maybe_finish(conn, seq: dict, now: datetime) -> bool:
    """Finish an active sequence with nothing waiting or in flight and every
    run settled (spec §7)."""
    seq = cs_store.sequences.get(seq["id"], db=conn)
    if seq is None or seq["state"] not in cs_store.ACTIVE:
        return False
    rows = cs_store.runs.list_for(seq["id"], db=conn)
    if any(r["state"] in ("waiting",) + IN_FLIGHT for r in rows):
        return False
    if not gate.all_settled(tuple(_run_fact(r, conn) for r in rows)):
        return False
    cs_store.sequences.update(seq["id"], state="finished", ended_at=iso(now),
                              lease_expires_at=None, db=conn)
    store.instrument_events.add(conn, seq["instrument_id"], "sequence_finished", by=HUB_BY,
                                detail={"sequence_id": seq["id"], "runs": _ran_count(rows)})
    return True


# ── /next ───────────────────────────────────────────────────────────────────

LOST_GO_AFTER = timedelta(seconds=15)


def _answer(decision: str, reason: str, *, run: Optional[dict] = None,
            item: Optional[int] = None) -> dict:
    return {"decision": decision, "reason": reason, "run": run, "item": item, "lease": [],
            "lease_expires_at": None}


def _payload(inst: dict, r: dict, method: Optional[str], data_file: str) -> dict:
    return {"id": r["id"], "vial": r["vial"], "name": r["name"], "kind": r["kind"],
            "method": method, "data_file": data_file, "instrument_name": cs_status.cs_name(inst)}


def _payload_problem(p: dict, settings: dict) -> Optional[str]:
    if not cs_rules.valid_sample_name(p["name"]):
        return f"the name {p['name']!r} is not one ChemStation accepts"
    if not cs_rules.valid_method(p["method"]):
        return "it has no valid method"
    if not cs_rules.valid_data_file(p["data_file"]):
        return "its data file name is not allowed"
    if not cs_rules.valid_vial(p["vial"], settings["tray_size"]):
        return "it has no valid vial"
    if not cs_rules.valid_sample_name(p["instrument_name"]):
        return "the GC's name is not one ChemStation accepts"
    return None


def _assignment(inst: dict, seq: dict, r: dict, now: datetime) -> tuple:
    """``(payload, fields)``: a waiting run that is leased keeps its attempt and
    data file (D17); any other gets attempt + 1 and a new name."""
    if r["state"] == "waiting" and r.get("leased_at") and r.get("data_file"):
        data_file, fields = r["data_file"], {}
    else:
        attempt = int(r.get("attempt") or 0) + 1
        data_file = sequence_rules.data_file_name(inst["id"], r["id"], attempt)
        fields = {"attempt": attempt, "data_file": data_file}
    method = r.get("method") or seq.get("method") or inst["settings"].get("default_method")
    return _payload(inst, r, method, data_file), fields


def _go(conn, inst: dict, seq: dict, run_id: int, facts, now: datetime, after: list) -> dict:
    run = cs_store.runs.get(run_id, db=conn)
    payload, fields = _assignment(inst, seq, run, now)
    problem = _payload_problem(payload, inst["settings"])
    if problem:
        cs_store.runs.update(run["id"], state="refused", ended_at=iso(now),
                             state_detail=f"the hub could not send this run: {problem}", db=conn)
        if _auto_pause(conn, seq, "refused", now, by=HUB_BY):
            after.append(("sequence-paused", {"instrument": _name(inst), "reason_code": "refused",
                                              "vial": run["vial"]}, None))
        return _answer("hold", "needs-a-person")
    fields.update(state="starting", started_at=iso(now), ended_at=None, state_detail=None,
                  method=payload["method"])
    cs_store.runs.update(run["id"], db=conn, **fields)
    return _answer("go", "go", run=payload)


def _lost_go(run_rows: list, block: Optional[dict], now: datetime) -> Optional[dict]:
    """Contract note 23: the one ``starting`` run, when the agent's status
    shows nothing in flight and the go is over 15 s old."""
    if block is None or block.get("run") is not None:
        return None
    starting = [r for r in run_rows if r["state"] == "starting"]
    if len(starting) != 1:
        return None
    went = parse_iso(starting[0].get("started_at"))
    if went is None or now - went < LOST_GO_AFTER:
        return None
    return starting[0]


def _go_again(conn, inst: dict, seq: dict, run: dict, facts, now: datetime) -> dict:
    log.warning("sequences: re-sending the go for run %s of %s (the first answer was lost)",
                run["id"], inst["id"])
    method = run.get("method") or seq.get("method") or inst["settings"].get("default_method")
    return _answer("go", "go", run=_payload(inst, run, method, run["data_file"]))


def _next_in(conn, inst: dict, seq: dict, restarted: bool, block: Optional[dict],
             now: datetime, after: list) -> dict:
    if seq["state"] == "draft":
        return _answer("stop", "stopped")
    if seq["state"] in cs_store.ACTIVE:
        fields: dict = {}
        if seq.get("first_ask_at") is None:
            fields["first_ask_at"] = iso(now)
        if seq["state"] == "starting":
            fields["state"] = "running"
        if fields:
            cs_store.sequences.update(seq["id"], db=conn, **fields)
        if restarted and seq.get("first_ask_at") is not None and seq["state"] == "running":
            if _auto_pause(conn, seq, "restarted", now):
                after.append(("agent-restarted", {"instrument": _name(inst),
                                                  "reason_code": "restarted",
                                                  "vial": current_vial(conn, seq)}, None))
        seq = cs_store.sequences.get(seq["id"], db=conn)
    run_rows = cs_store.runs.list_for(seq["id"], db=conn)
    facts = gate_facts(inst["id"], seq, run_rows, db=conn, now=now)
    d = gate.decide(facts)
    if d.decision == "go":
        return _go(conn, inst, seq, d.run_id, facts, now, after)
    if d.reason == "run-in-progress" and not restarted:
        lost = _lost_go(run_rows, block, now)
        if lost is not None:
            return _go_again(conn, inst, seq, lost, facts, now)
    if d.reason == "nothing-to-run" and _maybe_finish(conn, seq, now):
        after.append(("sequence-finished", {"instrument": _name(inst),
                                            "runs": _ran_count(run_rows)}, None))
        return _answer("stop", "stopped")
    return _answer(d.decision, d.reason, item=d.item)


def next_for_agent(iid: str, seq_id: int, *, restarted: bool, status: Optional[dict], db=None,
                   now=None) -> tuple:
    """``POST /api/agent/chemstation/sequences/<id>/next`` (contract §5):
    ``(status, answer)``. The facts, the decision and the go's marks are one
    transaction (BEGIN IMMEDIATE: two asks never both get a go)."""
    db = _db(db)
    now = utc_now(now)
    block = cs_status.clean_block(status) if status is not None else None
    after: list = []
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = cs_store.sequences.get(seq_id, db=conn)
            if seq is None or seq["instrument_id"] != iid:
                return 404, {"error": "unknown sequence"}
            inst = _inst(iid, conn)
            answer = _next_in(conn, inst, seq, bool(restarted), block, now, after)
    if block is not None:
        cs_status.record_block(iid, block, db=db, now=now)
    for event, facts, key in after:
        cs_status.alert(iid, event, facts, dedupe_key=key, db=db, now=now)
    cs_status.note_live(iid, sequence_id=seq_id, gate_reason=answer["reason"])
    _published(iid)
    return 200, answer
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_next.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences.py tests/chemstation/test_sequences_next.py
git commit -m "v9 H: /next through gate.decide, one go at a time, restart pause, lost go re-sent

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H14: The lease (D17): leased runs on a go, void on any other answer, `lease_view`

**Files:**
- Modify: `sequences.py` (`_go`, `_go_again`, `next_for_agent`, `view`; new `_with_lease`, `_void_lease`, `lease_view`)
- Test: `tests/chemstation/test_sequences_lease.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec D17 / §10 "The lease": a go carries the runs after it up to and
including the next QC, each with its data file already assigned (kept while it
stays leased and unstarted), and lease_expires_at (12 h); any other answer
voids it; lease_view names it while the agent is silent."""
from __future__ import annotations

from datetime import timedelta

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_store
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "26-1184", "kind": "sample", "vial": 4}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1185", "kind": "sample", "vial": 5}]


def _ask(cshub, seq_id, now):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db,
                                    now=now)[1]


def _silence(cshub, minutes=10):
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=minutes)),))


def test_a_go_carries_the_lease_up_to_the_qc(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, s3) = make_sequence(cshub.db, ROWS)
    now = utcnow()
    body = _ask(cshub, seq_id, now)
    assert body["run"]["id"] == blank
    assert [r["id"] for r in body["lease"]] == [s1, s2, qc]
    assert [r["data_file"] for r in body["lease"]] == [f"GC2_R{i:06d}" for i in (s1, s2, qc)]
    assert body["lease"][2]["kind"] == "qc" and body["lease"][0]["instrument_name"] == "GC-2"
    assert body["lease_expires_at"] == store._ts(now + timedelta(hours=12))
    for rid in (s1, s2, qc):
        r = cs_store.runs.get(rid, db=cshub.db)
        assert r["state"] == "waiting" and r["attempt"] == 1 and r["leased_at"]
    assert cs_store.runs.get(s3, db=cshub.db)["leased_at"] is None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["lease_expires_at"] == body["lease_expires_at"]


def test_a_run_kept_in_the_next_lease_keeps_its_name(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, _s3) = make_sequence(cshub.db, ROWS)
    first = _ask(cshub, seq_id, utcnow())
    cs_store.runs.update(blank, state="ended", ended_at=store.now_iso(), db=cshub.db)
    second = _ask(cshub, seq_id, utcnow())
    assert second["run"]["id"] == s1 and second["run"]["data_file"] == first["lease"][0]["data_file"]
    assert cs_store.runs.get(s1, db=cshub.db)["attempt"] == 1
    assert [r["data_file"] for r in second["lease"]] == [r["data_file"] for r in first["lease"][1:]]


def test_a_go_for_a_qc_has_no_lease(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                         {"name": "26-1183", "kind": "sample", "vial": 3}])
    body = _ask(cshub, seq_id, utcnow())
    assert body["decision"] == "go" and body["lease"] == [] and body["lease_expires_at"] is None


def test_any_other_answer_voids_the_lease(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, _s3) = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id, utcnow())
    held = _ask(cshub, seq_id, utcnow())                       # run-in-progress
    assert held["decision"] == "hold" and held["lease"] == []
    assert all(cs_store.runs.get(i, db=cshub.db)["leased_at"] is None for i in (s1, s2, qc))
    assert cs_store.sequences.get(seq_id, db=cshub.db)["lease_expires_at"] is None


def test_lease_view_while_the_agent_is_silent(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, _s3) = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id, utcnow())
    assert sequences.view(seq_id, db=cshub.db)["lease"] is None          # the agent is live
    _silence(cshub)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["agent_live"] is False
    assert v["lease"] == {"through_run_id": qc, "through_vial": 2, "run_ids": [s1, s2, qc],
                          "expires_at": body["lease_expires_at"]}
    later = utcnow() + timedelta(hours=13)
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    rows = cs_store.runs.list_for(seq_id, db=cshub.db)
    assert sequences.lease_view(seq, rows, agent_live=False, now=later) is None


def test_qc_only_stops_the_lease_before_a_sample(cshub):
    cshub.ready()
    cs_store.cs_instrument.start_qc_only("gc2", by="t", reason="test", at=store.now_iso(), db=cshub.db)
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1},
                                         {"name": "26-1183", "kind": "sample", "vial": 3}])
    body = _ask(cshub, seq_id, utcnow())
    assert body["decision"] == "go" and body["lease"] == []
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_lease.py -q`
Expected: FAIL (`body["lease"] == []` where three runs were expected, then `AttributeError: ... 'lease_view'`).

- [ ] **Step 3: Implement**

In `sequences.py`, add near the top constants:

```python
LEASE_HOURS = 12
```

Add these functions just above `def _go(`:

```python
def _with_lease(conn, inst: dict, seq: dict, go_run_id: int, facts, now: datetime,
                answer: dict) -> dict:
    """D17: ``gate.lease`` after the go, each run given its data file (kept
    while it stays leased and unstarted); runs that dropped out lose
    ``leased_at`` (Contract note 22); ``lease_expires_at`` = now + 12 h."""
    leased = []
    for rid in gate.lease(facts, go_run_id):
        r = cs_store.runs.get(rid, db=conn)
        if r is None or r["state"] != "waiting":
            break
        p, fields = _assignment(inst, seq, r, now)
        if _payload_problem(p, inst["settings"]):
            break
        if fields:
            fields["leased_at"] = iso(now)
            cs_store.runs.update(rid, db=conn, **fields)
        leased.append(p)
    keep = {p["id"] for p in leased}
    for r in cs_store.runs.list_for(seq["id"], db=conn):
        if r["state"] == "waiting" and r.get("leased_at") and r["id"] not in keep:
            cs_store.runs.update(r["id"], leased_at=None, db=conn)
    expires = iso(now + timedelta(hours=LEASE_HOURS)) if leased else None
    cs_store.sequences.update(seq["id"], lease_expires_at=expires, db=conn)
    answer["lease"], answer["lease_expires_at"] = leased, expires
    return answer


def _void_lease(conn, seq_id: int) -> None:
    """Any answer but a go voids the agent's lease; the hub mirrors it."""
    for r in cs_store.runs.list_for(seq_id, db=conn):
        if r["state"] == "waiting" and r.get("leased_at"):
            cs_store.runs.update(r["id"], leased_at=None, db=conn)
    seq = cs_store.sequences.get(seq_id, db=conn)
    if seq is not None and seq.get("lease_expires_at"):
        cs_store.sequences.update(seq_id, lease_expires_at=None, db=conn)


def lease_view(seq: dict, run_rows: list, *, agent_live: bool, now: datetime) -> Optional[dict]:
    """The runs the GC may still start on its own: only while the agent is
    silent and its lease has not expired (spec §10 "The lease")."""
    if agent_live or seq.get("state") not in cs_store.ACTIVE:
        return None
    expires = parse_iso(seq.get("lease_expires_at"))
    if expires is None or expires <= now:
        return None
    leased = sorted((r for r in run_rows if r["state"] == "waiting" and r.get("leased_at")),
                    key=lambda r: r["position"])
    if not leased:
        return None
    return {"through_run_id": leased[-1]["id"], "through_vial": leased[-1]["vial"],
            "run_ids": [r["id"] for r in leased], "expires_at": seq["lease_expires_at"]}
```

In `_go`, replace the last two lines:

```python
    cs_store.runs.update(run["id"], db=conn, **fields)
    return _answer("go", "go", run=payload)
```

with:

```python
    cs_store.runs.update(run["id"], db=conn, **fields)
    return _with_lease(conn, inst, seq, run["id"], facts, now, _answer("go", "go", run=payload))
```

In `_go_again`, replace:

```python
    return _answer("go", "go", run=_payload(inst, run, method, run["data_file"]))
```

with:

```python
    return _with_lease(conn, inst, seq, run["id"], facts, now,
                       _answer("go", "go", run=_payload(inst, run, method, run["data_file"])))
```

In `next_for_agent`, replace:

```python
            answer = _next_in(conn, inst, seq, bool(restarted), block, now, after)
```

with:

```python
            answer = _next_in(conn, inst, seq, bool(restarted), block, now, after)
            if answer["decision"] != "go":
                _void_lease(conn, seq_id)
```

In `view`, replace:

```python
        gate_out = _gate_view(conn, inst["id"], seq, run_rows, now)
        estimate = _eta(conn, inst, seq, run_rows, gate_out, now)
```

with:

```python
        gate_out = _gate_view(conn, inst["id"], seq, run_rows, now)
        estimate = _eta(conn, inst, seq, run_rows, gate_out, now)
        agent_live = _agent_live(conn, inst["id"], now)
        lease = lease_view(seq, run_rows, agent_live=agent_live, now=now)
```

and replace its `return` statement with:

```python
    return {"sequence": dict(seq, instrument_name=_name(inst)), "runs": runs_out, "gate": gate_out,
            "eta": estimate, "rack": {"tray_size": s["tray_size"], "blank_vial": s["blank_vial"],
                                      "qc_vial": s["qc_vial"], "cal_vial": s["cal_vial"]},
            "agent_live": agent_live, "lease": lease}
```

- [ ] **Step 4: Run it to pass (and the /next tests again)**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_lease.py tests/chemstation/test_sequences_next.py tests/chemstation/test_sequences_draft.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences.py tests/chemstation/test_sequences_lease.py
git commit -m "v9 H: the lease (D17) on every go, voided by any other answer; lease_view

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H15: `sequences.report_run` (online and offline) and the "ran while unreachable" alert

**Files:**
- Modify: `sequences.py` (new `report_run`, `_offline_note`; `next_for_agent`)
- Test: `tests/chemstation/test_sequences_report.py`

- [ ] **Step 1: Write the failing test**

```python
"""Contract §5 run reports: states map onto the run, repeats are idempotent, a
stale attempt is 409, a problem pauses and alerts, the last run ending
finishes; a leased waiting run's offline reports are accepted (offline = 1)
and the next /next sends one offline-runs alert."""
from __future__ import annotations

from datetime import datetime

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "AF26", "kind": "qc", "vial": 2}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _go(cshub, seq_id):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]


def _report(cshub, run_id, state, data_file, **extra):
    body = dict({"state": state, "at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                 "data_file": data_file, "error": None, "status_after": None}, **extra)
    return sequences.report_run("gc2", run_id, body, db=cshub.db)


def test_the_states_and_repeats(cshub):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert _report(cshub, blank, "started", df) == (200, {"ok": True, "run_state": "starting"})
    assert _report(cshub, blank, "running", df) == (200, {"ok": True, "run_state": "running"})
    assert _report(cshub, blank, "ended", df, status_after=OK_BLOCK, at="2026-12-01T10:00:00") == \
        (200, {"ok": True, "run_state": "ended"})
    assert _report(cshub, blank, "ended", df) == (200, {"ok": True, "run_state": "ended"})
    assert _report(cshub, blank, "running", df) == (200, {"ok": True, "run_state": "ended"})
    run = cs_store.runs.get(blank, db=cshub.db)
    assert run["state"] == "ended" and run["ended_at"] == cs_status.iso(
        cs_status.agent_local_to_utc("2026-12-01T10:00:00"))
    code, body = _report(cshub, blank, "failed", df)
    assert code == 409 and body["run_state"] == "ended"


def test_a_stale_attempt_is_409(cshub):
    cshub.ready()
    seq_id, (blank, s1, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert _report(cshub, blank, "started", df + "_2")[0] == 409
    assert _report(cshub, s1, "started", "GC2_R999999") == (409, {"error": "stale attempt"})


@pytest.mark.parametrize("body", [{"state": "exploded", "data_file": "GC2_R000001"},
                                  {"state": "ended", "data_file": "../x"}, {"state": "ended"}, "x"])
def test_bad_reports_are_400(cshub, body):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    assert sequences.report_run("gc2", blank, body, db=cshub.db)[0] == 400


def test_unknown_or_foreign_run_is_404(cshub):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert sequences.report_run("gc1", blank, {"state": "started", "data_file": df},
                                db=cshub.db)[0] == 404
    assert sequences.report_run("gc2", 999999, {"state": "started", "data_file": df},
                                db=cshub.db)[0] == 404


@pytest.mark.parametrize("state", ["failed", "refused", "unknown"])
def test_a_problem_pauses_and_alerts(cshub, alerts_seen, state):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert _report(cshub, blank, state, df, error="did not start")[1]["run_state"] == state
    run = cs_store.runs.get(blank, db=cshub.db)
    assert run["state_detail"] == "did not start"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == state
    assert alerts_seen[-1][0] == "sequence-paused" and alerts_seen[-1][1]["reason_code"] == state


def test_the_last_run_ending_finishes(cshub, alerts_seen):
    cshub.ready()
    seq_id, (blank,) = make_sequence(cshub.db, ROWS[:1])
    df = _go(cshub, seq_id)["run"]["data_file"]
    _report(cshub, blank, "ended", df)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    assert alerts_seen[-1][0] == "sequence-finished"


def test_offline_reports_for_leased_runs(cshub, alerts_seen):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, ROWS)
    body = _go(cshub, seq_id)
    lease = {r["id"]: r["data_file"] for r in body["lease"]}
    assert set(lease) == {s1, qc}
    _report(cshub, blank, "ended", body["run"]["data_file"], offline=True)
    for rid in (s1, qc):
        for state in ("started", "running", "ended"):
            assert _report(cshub, rid, state, lease[rid], offline=True)[0] == 200
    assert {cs_store.runs.get(i, db=cshub.db)["offline"] for i in (s1, qc)} == {1}
    nxt = _go(cshub, seq_id)
    assert (nxt["decision"], nxt["reason"]) == ("hold", "waiting-qc")
    offline = [a for a in alerts_seen if a[0] == "offline-runs"]
    assert len(offline) == 1 and offline[0][1]["runs"] == 3
    assert offline[0][2] == f"offline-runs:{seq_id}:{body['lease_expires_at']}"
    _go(cshub, seq_id)
    assert len([a for a in alerts_seen if a[0] == "offline-runs"]) == 1


def test_a_waiting_run_that_is_not_leased_is_stale(cshub):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, ROWS)
    _go(cshub, seq_id)
    _go(cshub, seq_id)                                     # a hold: the lease is void
    data_file = cs_store.runs.get(s1, db=cshub.db)["data_file"]
    assert _report(cshub, s1, "started", data_file, offline=True) == (409, {"error": "stale attempt"})
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_report.py -q`
Expected: FAIL with `AttributeError: module 'sequences' has no attribute 'report_run'`.

- [ ] **Step 3: Implement** (append to `sequences.py`)

```python
# ── run reports ─────────────────────────────────────────────────────────────

REPORT_MAP = {"started": "starting", "running": "running", "ended": "ended", "failed": "failed",
              "refused": "refused", "unknown": "unknown"}
_RANK = {"waiting": 0, "starting": 1, "running": 2, "ended": 3, "failed": 3, "refused": 3,
         "unknown": 3}


def report_run(iid: str, run_id: int, report: Any, *, db=None, now=None) -> tuple:
    """``POST /api/agent/chemstation/runs/<id>`` (contract §5): ``(status, answer)``."""
    if not isinstance(report, dict):
        return 400, {"error": "expected a JSON object"}
    state = report.get("state")
    if state not in REPORT_MAP:
        return 400, {"error": "state must be one of " + ", ".join(REPORT_MAP)}
    data_file = report.get("data_file")
    if not cs_rules.valid_data_file(data_file):
        return 400, {"error": "data_file must be the run's data file name"}
    offline = report.get("offline") is True
    error = report.get("error")
    error = error[:500] if isinstance(error, str) and error else None
    at = cs_status.agent_local_to_utc(report.get("at"))
    raw_after = report.get("status_after")
    after_block = cs_status.clean_block(raw_after) if raw_after is not None else None
    db = _db(db)
    now = utc_now(now)
    stamp = iso(at or now)
    after: list = []
    with store.connection(db) as conn:
        with store.write_txn(conn):
            run = cs_store.runs.get(run_id, db=conn)
            seq = cs_store.sequences.get(run["sequence_id"], db=conn) if run else None
            if run is None or seq is None or seq["instrument_id"] != iid:
                return 404, {"error": "unknown run"}
            cur = run["state"]
            leased_waiting = cur == "waiting" and bool(run.get("leased_at"))
            if (run.get("data_file") != data_file or cur in ("removed", "skipped")
                    or (cur == "waiting" and not leased_waiting)):
                return 409, {"error": "stale attempt"}
            new = REPORT_MAP[state]
            if new == cur:
                fields = {}
                if new == "starting" and at is not None:
                    fields["started_at"] = stamp          # the agent's own start time
                if offline and not run.get("offline"):
                    fields["offline"] = 1
                if fields:
                    cs_store.runs.update(run_id, db=conn, **fields)
                return 200, {"ok": True, "run_state": cur}
            if _RANK[new] < _RANK.get(cur, 0):
                return 200, {"ok": True, "run_state": cur}      # an older report: nothing changes
            if _RANK.get(cur, 0) == 3:
                return 409, {"error": f"the run already ended as {cur}", "run_state": cur}
            fields = {"state": new}
            if offline:
                fields["offline"] = 1
            if cur == "waiting" or new == "starting":
                fields["started_at"] = stamp
            if _RANK[new] == 3:
                fields["ended_at"] = stamp
            if new in PROBLEM_STATES:
                fields["state_detail"] = error or new
            cs_store.runs.update(run_id, db=conn, **fields)
            inst = _inst(iid, conn)
            if new in PROBLEM_STATES:
                _auto_pause(conn, seq, new, now)
                if seq["state"] in cs_store.ACTIVE:
                    after.append(("sequence-paused", {"instrument": _name(inst), "reason_code": new,
                                                      "vial": run["vial"]}, None))
            elif new == "ended" and _maybe_finish(conn, seq, now):
                after.append(("sequence-finished", {
                    "instrument": _name(inst),
                    "runs": _ran_count(cs_store.runs.list_for(seq["id"], db=conn))}, None))
    if after_block is not None:
        cs_status.record_block(iid, after_block, db=db, now=now)
    for event, facts, key in after:
        cs_status.alert(iid, event, facts, dedupe_key=key, db=db, now=now)
    _published(iid)
    return 200, {"ok": True, "run_state": new}


OFFLINE_SLACK = timedelta(minutes=1)   # agent times are whole seconds on the lab clock


def _offline_note(conn, inst: dict, seq: dict, after: list) -> None:
    """Contract note 24: after reports flagged offline, one default-priority
    alert per sequence and offline period (the lease they ran from)."""
    expires = parse_iso(seq.get("lease_expires_at"))
    if expires is None:
        return
    issued = expires - timedelta(hours=LEASE_HOURS) - OFFLINE_SLACK
    n = 0
    for r in cs_store.runs.list_for(seq["id"], db=conn):
        started = parse_iso(r.get("started_at"))
        if r.get("offline") and started is not None and started >= issued:
            n += 1
    if n:
        after.append(("offline-runs", {"instrument": _name(inst), "runs": n},
                      f"offline-runs:{seq['id']}:{seq['lease_expires_at']}"))
```

In `next_for_agent`, replace:

```python
            inst = _inst(iid, conn)
            answer = _next_in(conn, inst, seq, bool(restarted), block, now, after)
```

with:

```python
            inst = _inst(iid, conn)
            _offline_note(conn, inst, seq, after)
            answer = _next_in(conn, inst, seq, bool(restarted), block, now, after)
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_report.py tests/chemstation/test_sequences_lease.py tests/chemstation/test_sequences_next.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences.py tests/chemstation/test_sequences_report.py
git commit -m "v9 H: run reports (idempotent, stale 409, problems pause), offline leased runs, offline-runs alert

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H16: Pause, resume, cancel, edit runs (vials frozen, leased runs kept), resolve

**Files:**
- Modify: `sequences.py`, `qc_check.py` (`start_qc_only`)
- Test: `tests/chemstation/test_sequences_edit.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §7, §10 ways out: pause/resume/cancel (typed name), insert/remove/move
with vials frozen (inserts use sequence_rules.vial_for_insert), leased runs
not removable or movable while the agent is silent, and the resolve actions;
a QC is never passed by hand."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "26-1184", "kind": "sample", "vial": 4}, {"name": "AF26", "kind": "qc", "vial": 2}]


def _reason(fn, *a, **k):
    with pytest.raises(cs_status.Refused) as exc:
        fn(*a, **k)
    return exc.value.reason


def test_pause_resume(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    v = sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)
    assert v["sequence"]["state"] == "paused" and v["sequence"]["paused_by"] == "Ryan"
    sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)          # idempotent
    v = sequences.resume(seq_id, by="Ryan", db=cshub.db)
    assert v["sequence"]["state"] == "running" and v["sequence"]["pause_reason"] is None
    assert [r["op"] for r in cs_store.requests.list_for("gc2", db=cshub.db)] == ["wake"]
    assert _reason(sequences.resume, seq_id, by="Ryan", db=cshub.db) == "not-paused"


def test_cancel_needs_the_typed_name(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    assert _reason(sequences.cancel, seq_id, by="Ryan", confirm="GC-1", db=cshub.db) == "confirm"
    v = sequences.cancel(seq_id, by="Ryan", confirm=" gc-2", db=cshub.db)
    assert v["sequence"]["state"] == "cancelled" and v["gate"]["decision"] == "stop"
    assert _reason(sequences.cancel, seq_id, by="Ryan", confirm="GC-2", db=cshub.db) == "not-active"


def test_insert_uses_frozen_vials(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    v = sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "26-1185", "kind": "sample"}]}},
                            by="Ryan", db=cshub.db)
    new = v["runs"][-1]
    assert new["name"] == "26-1185" and new["vial"] == 5 and new["position"] == 5
    v = sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "AF26", "kind": "qc"}],
                                                "after": ids[0]}}, by="Ryan", db=cshub.db)
    assert [r["name"] for r in v["runs"]][:2] == ["Blank", "AF26"] and v["runs"][1]["vial"] == 2
    assert _reason(sequences.edit_runs, seq_id,
                   {"insert": {"rows": [{"name": "26-1186", "kind": "sample", "vial": 3}]}},
                   by="Ryan", db=cshub.db) == "vial"
    with pytest.raises(cs_status.BadRequest):
        sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "bad'name", "kind": "sample"}]}},
                            by="Ryan", db=cshub.db)


def test_remove_and_move_never_move_a_vial(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc) = make_sequence(cshub.db, ROWS)
    sequences.edit_runs(seq_id, {"remove": [s1]}, by="Ryan", db=cshub.db)
    v = sequences.edit_runs(seq_id, {"move": [qc, s2, blank]}, by="Ryan", db=cshub.db)
    by_id = {r["id"]: r for r in v["runs"]}
    assert by_id[s1]["state"] == "removed"
    assert {by_id[i]["vial"] for i in (blank, s2, qc)} == {1, 4, 2}
    assert [r["id"] for r in sorted(v["runs"], key=lambda r: r["position"])
            if r["state"] == "waiting"] == [qc, s2, blank]
    with pytest.raises(cs_status.BadRequest):
        sequences.edit_runs(seq_id, {"move": [qc, s2]}, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        sequences.edit_runs(seq_id, {"remove": [s2], "move": [s2]}, by="Ryan", db=cshub.db)


def test_only_waiting_runs_are_removed(cshub):
    cshub.ready()
    seq_id, (blank, *_r) = make_sequence(cshub.db, ROWS)
    cs_store.runs.update(blank, state="ended", db=cshub.db)
    assert _reason(sequences.edit_runs, seq_id, {"remove": [blank]}, by="Ryan",
                   db=cshub.db) == "not-waiting"


def test_leased_runs_stay_while_the_agent_is_silent(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc) = make_sequence(cshub.db, ROWS)
    sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=10)),))
    assert _reason(sequences.edit_runs, seq_id, {"remove": [s2]}, by="Ryan", db=cshub.db) == "leased"
    assert _reason(sequences.edit_runs, seq_id, {"move": [s2, s1, qc]}, by="Ryan",
                   db=cshub.db) == "leased"
    sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "26-1190", "kind": "sample"}]}},
                        by="Ryan", db=cshub.db)
    assert sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)["sequence"]["state"] == "paused"


def _problem(cshub, state="failed", kind="sample"):
    cshub.ready()
    rows = [{"name": "26-1183" if kind == "sample" else "AF26", "kind": kind, "vial": 3},
            {"name": "26-1184", "kind": "sample", "vial": 4}]
    seq_id, (r1, r2) = make_sequence(cshub.db, rows)
    cs_store.runs.update(r1, state=state, attempt=1, data_file="GC2_R000123",
                         ended_at=store.now_iso(), db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason=state, db=cshub.db)
    return seq_id, r1, r2


def test_retry_puts_the_run_back_first(cshub):
    seq_id, r1, r2 = _problem(cshub)
    v = sequences.resolve_run(seq_id, r1, action="retry", by="Ryan", db=cshub.db)
    run = next(r for r in v["runs"] if r["id"] == r1)
    assert run["state"] == "waiting" and run["resolution"] is None and run["vial"] == 3
    waiting = [r["id"] for r in sorted(v["runs"], key=lambda r: r["position"]) if r["state"] == "waiting"]
    assert waiting == [r1, r2]
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    body = sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]
    assert body["run"]["id"] == r1 and body["run"]["data_file"].endswith("_2")


def test_skip(cshub):
    seq_id, r1, _r2 = _problem(cshub)
    v = sequences.resolve_run(seq_id, r1, action="skip", by="Ryan", db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == r1)["state"] == "skipped"


def test_ran(cshub):
    seq_id, r1, _r2 = _problem(cshub, state="unknown")
    v = sequences.resolve_run(seq_id, r1, action="ran", by="Ryan", db=cshub.db)
    run = next(r for r in v["runs"] if r["id"] == r1)
    assert (run["state"], run["resolution"]) == ("ended", "ran")


def test_ran_only_for_an_unknown_run(cshub):
    seq_id, r1, _r2 = _problem(cshub, state="failed")
    assert _reason(sequences.resolve_run, seq_id, r1, action="ran", by="Ryan", db=cshub.db) == "action"


def test_a_qc_marked_ran_still_waits_for_its_verdict(cshub):
    seq_id, r1, _r2 = _problem(cshub, state="unknown", kind="qc")
    v = sequences.resolve_run(seq_id, r1, action="ran", by="Ryan", db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == r1)["resolution"] is None
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    assert sequences.view(seq_id, db=cshub.db)["gate"]["reason"] == "waiting-qc"


def _qc_without_verdict(cshub):
    cshub.ready()
    seq_id, (qc, s1) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1183", "kind": "sample", "vial": 3}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000321",
                         ended_at=store.now_iso(), db=cshub.db)
    return seq_id, qc, s1


def test_rerun_qc(cshub):
    seq_id, qc, s1 = _qc_without_verdict(cshub)
    v = sequences.resolve_run(seq_id, qc, action="rerun-qc", by="Ryan", db=cshub.db)
    old = next(r for r in v["runs"] if r["id"] == qc)
    assert old["resolution"] == "rerun-qc"
    waiting = [r for r in sorted(v["runs"], key=lambda r: r["position"]) if r["state"] == "waiting"]
    assert waiting[0]["kind"] == "qc" and waiting[0]["vial"] == 2 and waiting[1]["id"] == s1


def test_treat_as_failed(cshub):
    seq_id, qc, _s1 = _qc_without_verdict(cshub)
    sequences.resolve_run(seq_id, qc, action="treat-as-failed", by="Ryan", db=cshub.db)
    inst = cs_store.cs_instrument.get("gc2", db=cshub.db)
    assert inst["qc_only"]["by"] == "Ryan"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "qc-failed"
    kinds = [e["kind"] for e in store.instrument_events.list("gc2", db=cshub.db)]
    assert "qc_failed" in kinds and "qc_only_started" in kinds and "run_resolved" in kinds


@pytest.mark.parametrize("action", sequences.RESOLVE_ACTIONS)
def test_no_action_passes_a_qc(cshub, action):
    seq_id, qc, _s1 = _qc_without_verdict(cshub)
    try:
        sequences.resolve_run(seq_id, qc, action=action, by="Ryan", db=cshub.db)
    except cs_status.Refused:
        pass
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM qc_verdicts WHERE outcome='pass'").fetchone()[0] == 0
    v = sequences.view(seq_id, db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == qc)["verdict"] is None


def test_bad_actions(cshub):
    seq_id, r1, _r2 = _problem(cshub)
    with pytest.raises(cs_status.BadRequest):
        sequences.resolve_run(seq_id, r1, action="pass-it", by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        sequences.resolve_run(seq_id, 999999, action="skip", by="Ryan", db=cshub.db)


def test_start_qc_only_by_a_person(cshub):
    with pytest.raises(cs_status.BadRequest):
        qc_check.start_qc_only("gc2", by="Ryan", reason=" ", db=cshub.db)
    assert qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db) is True
    assert qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db) is False
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"]["reason"] == "drift"
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_edit.py -q`
Expected: FAIL with `AttributeError: module 'sequences' has no attribute 'pause'`.

- [ ] **Step 3: Implement `qc_check.start_qc_only`** — add `import live` and `import cs_status` to `qc_check.py`'s imports, change its `from cs_status import ...` line to `from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now`, and append:

```python
# ── QC only (spec §11) ──────────────────────────────────────────────────────

QC_BY = "QC check"


def start_qc_only(iid: str, *, by: str, reason: Any, db=None, conn=None) -> bool:
    """Turn QC only on (a person, or the verdict's transaction with ``conn``);
    False when it was already on. With ``conn`` the caller commits and publishes."""
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 200:
        raise BadRequest("give a reason (at most 200 characters)")
    now = utc_now()

    def apply(c) -> bool:
        if cs_store.cs_instrument.get(iid, db=c) is None:
            raise NotFound(f"unknown instrument {iid!r}")
        on = cs_store.cs_instrument.start_qc_only(iid, by=by, reason=reason.strip(), at=iso(now),
                                                 db=c)
        if on:
            store.instrument_events.add(c, iid, "qc_only_started", by=by,
                                        detail={"reason": reason.strip()})
        return on

    if conn is not None:
        return apply(conn)
    with store.connection(_db(db)) as c:
        with store.write_txn(c):
            on = apply(c)
    if on:
        live.publish("qc", {"instrument_id": iid})
        cs_status.note_live(iid, qc_only=True)
    return on
```

- [ ] **Step 4: Implement the edits** (append to `sequences.py`)

```python
# ── pause, resume, cancel ───────────────────────────────────────────────────

LEASED_TEXT = "The GC may already be running it; wait until it checks in."
RESOLVE_ACTIONS = ("retry", "skip", "ran", "rerun-qc", "treat-as-failed")


def pause(seq_id: int, *, by: str, reason: str, db=None, conn=None) -> dict:
    """Pause before the next vial (the run in progress finishes). With ``conn``
    (inside a caller's transaction) returns the sequence row; else the view."""
    now = utc_now()
    if conn is not None:
        return _pause_in(conn, _seq(seq_id, conn), by=by, reason=reason, now=now)
    db = _db(db)
    with store.connection(db) as c:
        with store.write_txn(c):
            seq = _pause_in(c, _seq(seq_id, c), by=by, reason=reason, now=now)
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


def resume(seq_id: int, *, by: str, db=None) -> dict:
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            if seq["state"] != "paused":
                raise Refused("not-paused", "Only a paused sequence can be resumed.")
            fields = {"state": "running" if seq.get("first_ask_at") else "starting",
                      "paused_at": None, "paused_by": None, "pause_reason": None}
            if fields["state"] == "starting":
                fields["started_at"] = iso(now)       # a fresh 2 minutes for the first ask
            cs_store.sequences.update(seq_id, db=conn, **fields)
            store.instrument_events.add(conn, seq["instrument_id"], "sequence_resumed", by=by,
                                        detail={"sequence_id": seq_id})
    wake_agent(seq["instrument_id"], by, db)
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


def cancel(seq_id: int, *, by: str, confirm: Any, db=None) -> dict:
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            inst = _inst(seq["instrument_id"], conn)
            if seq["state"] not in cs_store.ACTIVE:
                raise Refused("not-active", "Only a starting, running or paused sequence can be "
                                            "cancelled (discard a draft instead).")
            if not isinstance(confirm, str) or confirm.strip().casefold() != _name(inst).casefold():
                raise Refused("confirm", f"Type the GC's name ({_name(inst)}) to cancel.")
            cs_store.sequences.update(seq_id, state="cancelled", ended_at=iso(now),
                                      lease_expires_at=None, db=conn)
            store.instrument_events.add(conn, inst["id"], "sequence_cancelled", by=by,
                                        detail={"sequence_id": seq_id})
    log.warning("sequence %s on %s cancelled by %s", seq_id, seq["instrument_id"], by)
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


# ── edit runs (vials are frozen once started) ──────────────────────────────

VIAL_TEXT = {"clash": "Vial {vial} is already used by another run.",
             "over-tray": "Vial {vial} is past the tray's last vial.",
             "no-vial": "No free vial is left in the tray."}


def _front_position(rows: list) -> int:
    waiting = [r["position"] for r in rows if r["state"] == "waiting"]
    return min(waiting) if waiting else max((r["position"] for r in rows), default=0) + 1


def qc_only_position(rows: list) -> int:
    """Contract note 13: after the last waiting QC-only run, else first."""
    added = [r["position"] for r in rows if r["state"] == "waiting" and r.get("added_in_qc_only")]
    return max(added) + 1 if added else _front_position(rows)


def insert_rows(conn, seq: dict, inst: dict, rows: list, *, position: int,
                added_in_qc_only: bool, reuse_same_name: bool = False) -> list:
    """Insert runs at ``position`` with frozen-vial rules
    (``sequence_rules.vial_for_insert``). ``reuse_same_name`` ("Put back in
    the queue"): a typed vial is a preference that may repeat a vial only runs
    of the same name used; on a clash the run gets a free vial instead."""
    existing = [r for r in cs_store.runs.list_for(seq["id"], db=conn)
                if r["state"] != "removed" and r.get("vial") is not None]
    given: set = set()
    out = []
    for r in rows:
        if reuse_same_name:
            used = {x["vial"] for x in existing if x["name"].casefold() != r["name"].casefold()}
        else:
            used = {x["vial"] for x in existing}
        used |= given
        vial, problem = sequence_rules.vial_for_insert(r["kind"], r.get("vial"), used,
                                                       inst["settings"])
        typed = r.get("vial") is not None and problem is None
        if problem and reuse_same_name and r.get("vial") is not None:
            vial, problem = sequence_rules.vial_for_insert(r["kind"], None, used, inst["settings"])
        if problem:
            raise Refused("vial", VIAL_TEXT.get(problem, "No vial for this run.").format(
                vial=r.get("vial") if r.get("vial") is not None else vial))
        given.add(vial)
        out.append({"name": r["name"], "kind": r["kind"], "vial": vial,
                    "vial_pinned": 1 if typed else 0, "method": seq.get("method"),
                    "batch_id": r.get("batch_id"), "added_in_qc_only": 1 if added_in_qc_only else 0,
                    "note": r.get("note")})
    return cs_store.runs.insert(seq["id"], out, at_position=position, db=conn)


def _ids(arg: Any, what: str) -> list:
    if (not isinstance(arg, list) or not arg
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in arg)
            or len(set(arg)) != len(arg)):
        raise BadRequest(f"{what} takes a list of run ids, each once")
    return list(arg)


def _insert(conn, seq: dict, inst: dict, rows: list, arg: Any) -> dict:
    if not isinstance(arg, dict):
        raise BadRequest('insert takes {"rows": [...], "after": run id | null, "front": bool}')
    new = _clean_rows(arg.get("rows"))
    if not new:
        raise BadRequest("insert needs at least one row")
    for r in new:
        if not cs_rules.valid_sample_name(r["name"]):
            raise BadRequest(f"{r['name']!r} is not a name ChemStation accepts")
    after = arg.get("after")
    if after is not None:
        target = next((r for r in rows if r["id"] == after), None)
        if target is None:
            raise NotFound(f"run {after} is not in this sequence")
        position = target["position"] + 1
    elif arg.get("front") is True:
        position = _front_position(rows)
    else:
        position = max((r["position"] for r in rows), default=0) + 1
    ids = insert_rows(conn, seq, inst, new, position=position,
                      added_in_qc_only=inst.get("qc_only") is not None)
    return {"inserted": ids}


def _remove(conn, rows: list, arg: Any, leased: set) -> dict:
    ids = _ids(arg, "remove")
    by_id = {r["id"]: r for r in rows}
    for rid in ids:
        r = by_id.get(rid)
        if r is None:
            raise NotFound(f"run {rid} is not in this sequence")
        if r["state"] != "waiting":
            raise Refused("not-waiting", "Only waiting runs can be removed.")
        if rid in leased:
            raise Refused("leased", LEASED_TEXT)
    for rid in ids:
        cs_store.runs.update(rid, state="removed", leased_at=None, db=conn)
    return {"removed": ids}


def _move(conn, seq_id: int, rows: list, arg: Any, leased: set) -> dict:
    order = _ids(arg, "move")
    waiting = [r["id"] for r in sorted(rows, key=lambda r: r["position"]) if r["state"] == "waiting"]
    if sorted(order) != sorted(waiting):
        raise BadRequest("move takes every waiting run id once, in the new order")
    for rid in leased:
        if rid in waiting and waiting.index(rid) != order.index(rid):
            raise Refused("leased", LEASED_TEXT)
    cs_store.runs.move(seq_id, order, db=conn)
    return {"moved": order}


def edit_runs(seq_id: int, op: Any, *, by: str, db=None) -> dict:
    """``{"insert": {...}}`` | ``{"remove": [ids]}`` | ``{"move": [ids]}`` on
    a starting/running/paused sequence; vials never move (spec §7)."""
    if not isinstance(op, dict) or len(op) != 1 or next(iter(op)) not in ("insert", "remove", "move"):
        raise BadRequest('send exactly one of "insert", "remove" or "move"')
    kind, arg = next(iter(op.items()))
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            if seq["state"] not in cs_store.ACTIVE:
                raise Refused("not-active", "Runs change only while the sequence is starting, "
                                            "running or paused (edit the draft instead).")
            inst = _inst(seq["instrument_id"], conn)
            rows = cs_store.runs.list_for(seq_id, db=conn)
            lv = lease_view(seq, rows, agent_live=_agent_live(conn, inst["id"], now), now=now)
            leased = set(lv["run_ids"]) if lv else set()
            if kind == "insert":
                detail = _insert(conn, seq, inst, rows, arg)
            elif kind == "remove":
                detail = _remove(conn, rows, arg, leased)
            else:
                detail = _move(conn, seq_id, rows, arg, leased)
            store.instrument_events.add(conn, inst["id"], "sequence_edited", by=by,
                                        detail=dict(detail, sequence_id=seq_id))
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


# ── resolve (every hold has a way out; a QC is never passed by hand) ───────

def resolve_run(seq_id: int, run_id: int, *, action: Any, by: str, db=None) -> dict:
    if action not in RESOLVE_ACTIONS:
        raise BadRequest("action must be one of " + ", ".join(RESOLVE_ACTIONS))
    import qc_check
    db = _db(db)
    now = utc_now()
    finished = qc_only = False
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            run = cs_store.runs.get(run_id, db=conn) if isinstance(run_id, int) else None
            if run is None or run["sequence_id"] != seq_id:
                raise NotFound(f"run {run_id} is not in this sequence")
            inst = _inst(seq["instrument_id"], conn)
            if action in ("retry", "skip", "ran"):
                if run["state"] not in PROBLEM_STATES or run.get("resolution") is not None:
                    raise Refused("action", "Only a failed, refused or unknown run can be retried, "
                                            "skipped or marked as run.")
                if action == "ran" and run["state"] != "unknown":
                    raise Refused("action", "Only an unknown run can be marked as run.")
            else:
                v = cs_store.verdicts.first_for_run(run_id, db=conn)
                if (run["kind"] != "qc" or run["state"] != "ended" or run.get("resolution")
                        or (v and v["outcome"] in ("pass", "fail"))):
                    raise Refused("action", "Only a QC run that ended without a verdict can be "
                                            "re-run or treated as failed.")
            if action == "retry":
                cs_store.runs.update(run_id, state="waiting", resolution=None, resolved_by=by,
                                     note="retried", state_detail=None, ended_at=None,
                                     leased_at=None, db=conn)
                waiting = [r["id"] for r in sorted(cs_store.runs.list_for(seq_id, db=conn),
                                                   key=lambda r: r["position"])
                           if r["state"] == "waiting"]
                cs_store.runs.move(seq_id, [run_id] + [i for i in waiting if i != run_id], db=conn)
            elif action == "skip":
                cs_store.runs.update(run_id, state="skipped", resolution="skip", resolved_by=by,
                                     db=conn)
            elif action == "ran":
                cs_store.runs.update(run_id, state="ended", ended_at=run.get("ended_at") or iso(now),
                                     resolution=None if run["kind"] == "qc" else "ran",
                                     resolved_by=by, note="it ran (a person said so)", db=conn)
            elif action == "rerun-qc":
                cs_store.runs.update(run_id, resolution="rerun-qc", resolved_by=by, note="no result",
                                     db=conn)
                insert_rows(conn, seq, inst, [{"name": run["name"], "kind": "qc", "vial": None,
                                               "batch_id": run.get("batch_id")}],
                            position=_front_position(cs_store.runs.list_for(seq_id, db=conn)),
                            added_in_qc_only=inst.get("qc_only") is not None)
            else:
                cs_store.runs.update(run_id, resolution="treat-as-failed", resolved_by=by, db=conn)
                qc_only = qc_check.start_qc_only(inst["id"], by=by, reason="QC treated as failed",
                                                 conn=conn)
                current = cs_store.sequences.get(seq_id, db=conn)
                if current["state"] in IN_FLIGHT:
                    _pause_in(conn, current, by=by, reason="qc-failed", now=now)
                store.instrument_events.add(conn, inst["id"], "qc_failed", by=by,
                                            detail={"run_id": run_id, "treated_as_failed": True})
            store.instrument_events.add(conn, inst["id"], "run_resolved", by=by, detail={
                "sequence_id": seq_id, "run_id": run_id, "action": action})
            if action in ("skip", "ran"):
                finished = _maybe_finish(conn, seq, now)
    if qc_only:
        live.publish("qc", {"instrument_id": inst["id"]})
        cs_status.note_live(inst["id"], qc_only=True)
    if finished:
        cs_status.alert(inst["id"], "sequence-finished", {"instrument": _name(inst)}, db=db, now=now)
    _published(inst["id"])
    return view(seq_id, db=db)
```

- [ ] **Step 5: Run it to pass (and the other sequence tests)**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_edit.py tests/chemstation/test_sequences_next.py tests/chemstation/test_sequences_lease.py tests/chemstation/test_sequences_report.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add sequences.py qc_check.py tests/chemstation/test_sequences_edit.py
git commit -m "v9 H: pause/resume/cancel, edit runs with frozen vials and kept leases, resolve actions

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H17: Run problem events pause the active sequence and alert

**Files:**
- Modify: `cs_status.py` (replace `add_events`)
- Test: `tests/chemstation/test_cs_problem_events.py`

- [ ] **Step 1: Write the failing test**

```python
"""Contract §5 events / spec §10: stuck, error, no-injection and external-run
pause an active sequence and alert (external-run as pc-used); a re-sent batch
never pauses again; no active sequence, no pause and no alert."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

import cs_status
import cs_store
import sequences
import store

ROWS = [{"name": "26-1183", "kind": "sample", "vial": 3}, {"name": "26-1184", "kind": "sample", "vial": 4}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _ev(seq, kind, to="ERROR"):
    return {"seq": seq, "at": "2026-12-01T10:00:00", "kind": kind, "from": "RUN", "to": to,
            "method": "SIMDISTB.M", "data_file": "GC2_R000001", "detail": None}


def _running(cshub):
    cshub.ready()
    seq_id, (r1, _r2) = make_sequence(cshub.db, ROWS)
    cs_store.runs.update(r1, state="running", attempt=1, data_file="GC2_R000001",
                         started_at=store.now_iso(), db=cshub.db)
    return seq_id


@pytest.mark.parametrize("kind", ["stuck", "error", "no-injection"])
def test_a_run_problem_pauses_and_alerts(cshub, alerts_seen, kind):
    seq_id = _running(cshub)
    assert cs_status.add_events("gc2", [_ev(10, kind)], db=cshub.db) == 10
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == kind
    event, facts, key = alerts_seen[0]
    assert event == "sequence-paused" and facts["reason_code"] == kind and facts["vial"] == 3
    assert key == "cs-event:gc2:10"


def test_someone_used_the_pc(cshub, alerts_seen):
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(11, "external-run", to="PRERUN")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "external-run"
    assert alerts_seen[0][0] == "pc-used"


def test_a_resent_problem_never_pauses_again(cshub, alerts_seen):
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(10, "error")], db=cshub.db)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    cs_status.add_events("gc2", [_ev(10, "error")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"
    assert len(alerts_seen) == 1


def test_no_active_sequence_no_pause_no_alert(cshub, alerts_seen):
    cshub.ready()
    cs_status.add_events("gc2", [_ev(1, "error")], db=cshub.db)
    assert alerts_seen == [] and len(cs_store.timeline.list_for("gc2", db=cshub.db)) >= 1


def test_a_problem_while_paused_still_alerts(cshub, alerts_seen):
    seq_id = _running(cshub)
    sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)
    cs_status.add_events("gc2", [_ev(12, "stuck", to="NOTREADY")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "person"
    assert alerts_seen[0][0] == "sequence-paused"


def test_ordinary_events_change_nothing(cshub, alerts_seen):
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(20, "state", to="RUN"), _ev(21, "post-run")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running" and alerts_seen == []
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_problem_events.py -q`
Expected: FAIL (`assert 'running' == 'paused'`: H4 only stores events).

- [ ] **Step 3: Implement** — in `cs_status.py`, replace the whole function `add_events` with:

```python
def add_events(iid: str, events: Any, *, db=None, now=None) -> int:
    """Store the agent's events (only those newer than the highest stored)
    and return ``acked_seq``. A new ``stuck``/``error``/``no-injection``/
    ``external-run`` while a sequence is active pauses it (if running) and
    alerts once per event (spec §10)."""
    import sequences
    rows, last = _clean_events(events)
    db = _db(db)
    now = utc_now(now)
    problems: list = []
    seq_id = vial = None
    name = iid
    paused = False
    with store.connection(db) as conn:
        with store.write_txn(conn):
            before = cs_store.timeline.max_seq(iid, db=conn)
            fresh = [r for r in rows if r["agent_seq"] > before]
            if fresh:
                cs_store.timeline.add_many(iid, fresh, received_at=iso(now), db=conn)
            problems = [r for r in fresh if r["kind"] in PROBLEM_KINDS]
            seq = cs_store.sequences.active_for(iid, db=conn) if problems else None
            if seq is not None:
                inst = cs_store.cs_instrument.get(iid, db=conn)
                name = (inst or {}).get("name") or iid
                seq_id = seq["id"]
                vial = sequences.current_vial(conn, seq)
                if seq["state"] in ("starting", "running"):
                    sequences.pause(seq_id, by="ChemStation", reason=problems[0]["kind"], conn=conn)
                    paused = True
    if fresh:
        live.publish("instrument", {"instrument_id": iid})
    if seq_id is not None:
        if paused:
            live.publish("sequence", {"instrument_id": iid})
        for p in problems:
            alert(iid, "pc-used" if p["kind"] == "external-run" else "sequence-paused",
                  {"instrument": name, "reason_code": p["kind"], "vial": vial,
                   "state": p.get("to_state") or p.get("from_state")},
                  dedupe_key=f"cs-event:{iid}:{p['agent_seq']}", db=db, now=now)
    return max(last, before, 0)
```

- [ ] **Step 4: Run it to pass (and H4's tests)**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_problem_events.py tests/chemstation/test_cs_events.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cs_status.py tests/chemstation/test_cs_problem_events.py
git commit -m "v9 H: run problem events pause the active sequence and alert once

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H18: `qc_check.on_final`: the verdict and the failed-QC transaction

**Files:**
- Modify: `qc_check.py`
- Test: `tests/chemstation/test_qc_verdict.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §9: which samples are judged, the verdict recorded (first revision
counts), no-verdict alerts, and a fail committing verdict + QC only + pause +
review notes in ONE transaction, with the alert only after the commit."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import UID2, cshub, make_sequence, qc_row, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import store


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _kinds(db):
    return [e["kind"] for e in store.instrument_events.list("gc2", db=db)]


def _af26(cshub, dt="2026-12-01 10:00:00", **kw):
    return cshub.final_sample("gc2", "AF26", dt, qc_row(**kw))


def _qc_run(cshub, sid=None):
    seq_id, (qc, nxt) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                 {"name": "26-1185", "kind": "sample", "vial": 13}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000777",
                         ended_at=store.now_iso(), db=cshub.db)
    if sid is not None:
        cs_store.runs.update(qc, sample_id=sid, db=cshub.db)
    return seq_id, qc, nxt


def test_an_unlinked_af26_is_judged(cshub, no_lem, alerts_seen):
    cshub.seed_limits()
    sid = _af26(cshub)
    out = qc_check.on_final(sid, db=cshub.db)
    assert out["outcome"] == "pass" and out["first"] is True
    v = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
    assert v["qc_name"] == "AF26" and v["run_id"] is None and len(v["cuts"]) == 5
    assert v["limits"]["uid"] == UID2 and v["limits"]["fetched_at"]
    assert "qc_verdict" in _kinds(cshub.db) and alerts_seen == []


def test_a_linked_qc_run_is_judged_with_its_run(cshub, no_lem):
    cshub.seed_limits()
    sid = _af26(cshub)
    _seq, qc, _n = _qc_run(cshub, sid)
    qc_check.on_final(sid, db=cshub.db)
    assert cs_store.verdicts.first_for_run(qc, db=cshub.db)["outcome"] == "pass"


def test_a_sample_run_is_never_judged(cshub, no_lem):
    cshub.seed_limits()
    sid = _af26(cshub)
    _seq, (run,) = make_sequence(cshub.db, [{"name": "AF26", "kind": "sample", "vial": 3}])
    cs_store.runs.update(run, sample_id=sid, db=cshub.db)
    assert qc_check.on_final(sid, db=cshub.db) is None


def test_other_lab_ids_are_not_qcs(cshub, no_lem):
    cshub.seed_limits()
    sid = cshub.final_sample("gc2", "26-1183", "2026-12-01 10:00:00", qc_row())
    assert qc_check.on_final(sid, db=cshub.db) is None
    assert cs_store.verdicts.for_sample(sid, db=cshub.db) == []


def test_each_revision_is_judged_once_and_only_the_first_counts(cshub, no_lem):
    cshub.seed_limits()
    sid = _af26(cshub)
    qc_check.on_final(sid, db=cshub.db)
    assert qc_check.on_final(sid, db=cshub.db) is None
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            store.add_revision(conn, sid, qc_row(fail="FBP"), reason="reprocess")
    out = qc_check.on_final(sid, db=cshub.db)
    assert out["outcome"] == "fail" and out["first"] is False
    assert cs_store.verdicts.first_for_sample(sid, db=cshub.db)["outcome"] == "pass"
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is None


@pytest.mark.parametrize("stored_hours_ago", [None, 30])
def test_missing_or_old_limits_are_no_verdict_and_alert(cshub, no_lem, alerts_seen, stored_hours_ago):
    if stored_hours_ago is not None:
        cshub.seed_limits(at=utcnow() - timedelta(hours=stored_hours_ago))
    sid = _af26(cshub)
    _qc_run(cshub, sid)
    assert qc_check.on_final(sid, db=cshub.db)["outcome"] == "no-verdict"
    assert alerts_seen == [("qc-no-limits", {"instrument": "GC-2"}, f"qc-no-limits:{sid}")]


def _fail_setup(cshub):
    cshub.ready()
    before = cshub.final_sample("gc2", "26-1183", "2026-12-01 09:30:00")
    blank = cshub.final_sample("gc2", "Blank", "2026-12-01 09:40:00", is_blank=1)
    cal = cshub.final_sample("gc2", "CAL D2887", "2026-12-01 09:45:00")
    old = cshub.final_sample("gc2", "26-1100", "2026-11-29 09:00:00")
    store.samples.update(before, review_note="late blank (x)", db=cshub.db)
    sid = _af26(cshub, fail="90% Recovery")
    seq_id, qc, nxt = _qc_run(cshub, sid)
    return {"before": before, "blank": blank, "cal": cal, "old": old, "sid": sid, "seq": seq_id}


def test_a_fail_commits_everything_together(cshub, no_lem, alerts_seen):
    s = _fail_setup(cshub)
    out = qc_check.on_final(s["sid"], db=cshub.db)
    assert out["outcome"] == "fail" and out["noted"] == [s["before"]]
    inst = cs_store.cs_instrument.get("gc2", db=cshub.db)
    assert inst["qc_only"]["by"] == "QC check"
    seq = cs_store.sequences.get(s["seq"], db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "qc-failed"
    assert store.samples.get(s["before"], db=cshub.db)["review_note"].startswith(
        "late blank (x); ran before a failed QC (2026-12-01 10:00)")
    for key in ("blank", "cal", "old"):
        assert store.samples.get(s[key], db=cshub.db)["review_note"] is None
    assert {"qc_verdict", "qc_failed", "qc_only_started", "sequence_paused"} <= set(_kinds(cshub.db))
    event, facts, key = alerts_seen[0]
    assert event == "qc-failed" and facts["cut"] == "90%" and facts["vial"] == 13
    assert facts["value"] < facts["low"] and key == f"qc-failed:{s['sid']}"


def test_a_failure_inside_the_fail_transaction_commits_nothing(cshub, no_lem, alerts_seen,
                                                               monkeypatch):
    s = _fail_setup(cshub)

    def boom(*a, **k):
        raise RuntimeError("after the verdict insert")
    monkeypatch.setattr(cs_store.cs_instrument, "start_qc_only", boom)
    with pytest.raises(RuntimeError):
        qc_check.on_final(s["sid"], db=cshub.db)
    assert cs_store.verdicts.for_sample(s["sid"], db=cshub.db) == []
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is None
    assert cs_store.sequences.get(s["seq"], db=cshub.db)["state"] == "running"
    assert store.samples.get(s["before"], db=cshub.db)["review_note"] == "late blank (x)"
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0] == 0
    assert alerts_seen == []


def test_the_alert_goes_after_the_commit(cshub, no_lem, monkeypatch):
    s = _fail_setup(cshub)
    seen = []

    def check_committed(iid, event, facts, **k):
        with store.connection(cshub.db) as conn:        # a new connection sees commits only
            seen.append((event,
                         conn.execute("SELECT COUNT(*) FROM qc_verdicts").fetchone()[0],
                         conn.execute("SELECT state FROM sequences WHERE id=?",
                                      (s["seq"],)).fetchone()[0]))
    monkeypatch.setattr(cs_status, "alert", check_committed)
    qc_check.on_final(s["sid"], db=cshub.db)
    assert seen == [("qc-failed", 1, "paused")]


def test_samples_before_fail_start_after_the_last_pass(cshub, no_lem):
    cshub.ready()
    early = cshub.final_sample("gc2", "26-1001", "2026-12-01 08:30:00")
    passed = _af26(cshub, dt="2026-12-01 09:00:00")
    qc_check.on_final(passed, db=cshub.db)
    late = cshub.final_sample("gc2", "26-1002", "2026-12-01 09:30:00")
    out = qc_check.samples_before_fail("gc2", {"injection_dt": "2026-12-01 10:00:00"}, db=cshub.db)
    assert [x["sample_id"] for x in out] == [late] and early not in [x["sample_id"] for x in out]
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_verdict.py -q`
Expected: FAIL with `AttributeError: module 'qc_check' has no attribute 'on_final'`.

- [ ] **Step 3: Implement** — add `import re` and `import sequences` to `qc_check.py`'s imports, and append:

```python
# ── verdicts (spec §9) ──────────────────────────────────────────────────────

NOTE = "ran before a failed QC ({when})"


def _results(rev: Optional[dict]) -> dict:
    return (_results_of(rev.get("results")) or {}) if rev else {}


def _cut_label(test: Any) -> Optional[str]:
    """LEM's test name ending as alerts_text's cut label ("90%", "IBP")."""
    end = str(test or "").rsplit(",", 1)[-1].strip()
    m = re.fullmatch(r"(\d{1,2})%\s*Recovery", end, re.IGNORECASE)
    if m:
        return f"{int(m.group(1))}%"
    return end.upper() if end.upper() in ("IBP", "FBP") else None


def _first_failed_cut(verdict) -> dict:
    for c in verdict.cuts:
        if not c.get("ok"):
            return {"cut": _cut_label(c.get("test")), "value": c.get("value"),
                    "low": c.get("low"), "high": c.get("high")}
    return {}


def _limits_record(specs) -> dict:
    if specs is None:
        return {"source": None}
    return {"source": "lem", "uid": specs.uid, "fetched_at": iso(specs.fetched_at),
            "specs": [{"test": t, "low": sp.low, "high": sp.high, "expected": sp.expected,
                       "correction": sp.correction} for (_n, t), sp in specs.specs.items()]}


def _skip_names(conn, inst: dict) -> set:
    """Lab IDs that are not customer samples: the CAL name and QC names."""
    names = set()
    if inst["settings"].get("cal_name"):
        names.add(inst["settings"]["cal_name"].strip().casefold())
    for v in cs_store.verdicts.list_for(inst["id"], limit=200, db=conn):
        names.add(str(v["qc_name"]).strip().casefold())
    specs = limits(inst["id"], db=conn, fetch=False)
    if specs is not None:
        names |= set(specs.targets)
    return names


def samples_before_fail(iid: str, verdict: dict, *, db=None) -> list:
    """This GC's samples other than blanks, CAL and QC, injected after the
    latest of (the last passing QC, the end of the last QC only, 24 h before)
    and before the failed QC (spec §9; bounds from qc_gate)."""
    with store.connection(_db(db)) as conn:
        inst = cs_store.cs_instrument.get(iid, db=conn)
        failed = store.local_dt(verdict["injection_dt"])
        last_pass = cs_store.verdicts.last_pass(iid, before_local=failed, db=conn)
        ended = cs_status.to_local(inst["qc_only_ended_at"]) if inst.get("qc_only_ended_at") else None
        start, end = qc_gate.samples_before_bounds(
            failed, store.local_dt(last_pass["injection_dt"]) if last_pass else None, ended)
        start, end = store.local_dt(start), store.local_dt(end)
        skip = _skip_names(conn, inst)
        out = []
        for r in conn.execute("SELECT id, lab_id, injection_dt, status FROM samples "
                              "WHERE instrument_id=? AND injection_dt > ? AND injection_dt < ? "
                              "AND is_blank=0 ORDER BY injection_dt, id", (iid, start, end)):
            if (r["lab_id"] or "").strip().casefold() in skip:
                continue
            run = cs_store.runs.by_sample(r["id"], db=conn)
            if run is not None and run["kind"] in ("blank", "cal", "qc"):
                continue
            out.append({"sample_id": r["id"], "lab_id": r["lab_id"],
                        "injection_dt": r["injection_dt"], "status": r["status"]})
    return out


def _fail_in(conn, inst: dict, s: dict, verdict, now: datetime) -> dict:
    """A failed first verdict's effects, inside the verdict's transaction:
    QC only on, the active sequence paused, the review notes (spec §9)."""
    import pipeline
    iid = inst["id"]
    started = start_qc_only(iid, by=QC_BY, reason=f"QC failed: {verdict.reason}"[:200], conn=conn)
    store.instrument_events.add(conn, iid, "qc_failed", by=QC_BY,
                                detail={"sample_id": s["id"], "reason": verdict.reason})
    seq = cs_store.sequences.active_for(iid, db=conn)
    paused = vial = None
    if seq is not None:
        vial = sequences.current_vial(conn, seq)
        if seq["state"] in ("starting", "running"):
            sequences.pause(seq["id"], by=QC_BY, reason="qc-failed", conn=conn)
            paused = seq["id"]
    note = NOTE.format(when=str(s["injection_dt"])[:16])
    noted = []
    for x in samples_before_fail(iid, {"injection_dt": s["injection_dt"]}, db=conn):
        current = store.samples.get(x["sample_id"], db=conn).get("review_note")
        if current and note in current:
            continue
        combined = "; ".join(p for p in (current, note) if p)
        store.samples.update(x["sample_id"], review_note=pipeline._review_note(
            conn, x["sample_id"], combined), db=conn)
        noted.append(x["sample_id"])
    return {"paused": paused, "vial": vial, "noted": noted, "qc_only_started": started}


def _after_verdict(db, now, inst: dict, s: dict, verdict, first: bool,
                   fail: Optional[dict]) -> None:
    """After the commit: live updates and the alert (never inside the transaction)."""
    iid = inst["id"]
    live.publish("qc", {"instrument_id": iid})
    if fail is not None:
        live.publish_samples(fail["noted"])
        cs_status.note_live(iid, qc_only=True)
        if fail["paused"]:
            live.publish("sequence", {"instrument_id": iid})
        cs_status.alert(iid, "qc-failed", dict({"instrument": inst.get("name") or iid,
                                                "vial": fail["vial"]}, **_first_failed_cut(verdict)),
                        dedupe_key=f"qc-failed:{s['id']}", db=db, now=now)
    elif first and verdict.outcome == "no-verdict":
        cs_status.alert(iid, "qc-no-limits", {"instrument": inst.get("name") or iid},
                        dedupe_key=f"qc-no-limits:{s['id']}", db=db, now=now)


def _record(db, now, inst: dict, s: dict, rev_no: int, run: Optional[dict], qc_name: str,
            verdict, specs) -> dict:
    iid = inst["id"]
    fail = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            first = cs_store.verdicts.first_for_sample(s["id"], db=conn) is None
            vid = cs_store.verdicts.add(
                sample_id=s["id"], revision=rev_no, instrument_id=iid,
                run_id=run["id"] if run else None, qc_name=qc_name, injection_dt=s["injection_dt"],
                at=iso(now), outcome=verdict.outcome, reason=verdict.reason,
                cuts=[dict(c) for c in verdict.cuts], limits=_limits_record(specs), first=first,
                db=conn)
            store.instrument_events.add(conn, iid, "qc_verdict", by=QC_BY, detail={
                "sample_id": s["id"], "revision": rev_no, "outcome": verdict.outcome,
                "first": first, "run_id": run["id"] if run else None})
            if first and verdict.outcome == "fail":
                fail = _fail_in(conn, inst, s, verdict, now)
    _after_verdict(db, now, inst, s, verdict, first, fail)
    return {"verdict_id": vid, "outcome": verdict.outcome, "first": first,
            "noted": (fail or {}).get("noted", [])}


def on_final(sample_id: int, *, db=None, now=None) -> Optional[dict]:
    """Judge a sample whose revision just became final, if it is a QC: linked
    to a ``qc`` run, or unlinked and named like a QC sample LEM lists for this
    GC (spec §9 "Which samples"). Each revision is judged once."""
    db = _db(db)
    now = utc_now(now)
    s = store.samples.get(sample_id, db=db)
    if s is None or s.get("status") != "final" or s.get("current_revision") is None:
        return None
    rev_no = s["current_revision"]
    if any(v.get("revision") == rev_no for v in cs_store.verdicts.for_sample(sample_id, db=db)):
        return None
    iid = s["instrument_id"]
    run = cs_store.runs.by_sample(sample_id, db=db)
    if run is not None and run["kind"] != "qc":
        return None
    lab = (s.get("lab_id") or "").strip()
    if run is None:
        known = limits(iid, db=db, now=now, fetch=False) or limits(iid, db=db, now=now)
        if known is None or lab.casefold() not in known.targets:
            return None
    specs = limits(iid, db=db, now=now)
    qc_name = (run["name"] if run else lab).strip()
    inst = cs_store.cs_instrument.get(iid, db=db)
    tests = specs.targets.get(qc_name.casefold(), ()) if specs else ()
    columns = cs_settings.qc_columns_for(inst["settings"], tests)
    verdict = qc_gate.judge(_results(store.get_revision(sample_id, rev_no, db=db)), qc_name,
                            specs, columns, forms_for(iid, db=db), now)
    return _record(db, now, inst, s, rev_no, run, qc_name, verdict, specs)
```

- [ ] **Step 4: Run it to pass (and the QC-only start test from H16)**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_verdict.py tests/chemstation/test_sequences_edit.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add qc_check.py tests/chemstation/test_qc_verdict.py
git commit -m "v9 H: QC verdict on final; a fail commits verdict, QC only, pause and notes together

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H19: `qc_check.rejudge_pending`

**Files:**
- Modify: `qc_check.py`
- Test: `tests/chemstation/test_qc_rejudge.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §9 no verdict: re-judged in place when fresh limits return (only for
runs of an active sequence); a re-judged fail starts QC only like any fail."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import cshub, make_sequence, qc_row, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import sequences
import store


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append(event))
    return seen


def _no_verdict(cshub, **row):
    cshub.ready()
    cshub.seed_limits(at=utcnow() - timedelta(hours=30))           # too old to judge
    seq_id, (qc, _s) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1185", "kind": "sample", "vial": 13}])
    sid = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row(**row))
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000555", sample_id=sid,
                         ended_at=store.now_iso(), db=cshub.db)
    assert qc_check.on_final(sid, db=cshub.db)["outcome"] == "no-verdict"
    return seq_id, sid


def test_rejudged_when_limits_return(cshub, no_lem, alerts_seen):
    seq_id, sid = _no_verdict(cshub)
    first = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
    assert qc_check.rejudge_pending(db=cshub.db) == 0                # still too old
    cshub.seed_limits()
    qc_check.reset_cache()
    assert qc_check.rejudge_pending(db=cshub.db) == 1
    again = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
    assert again["id"] == first["id"] and again["outcome"] == "pass" and again["updated_at"]
    assert sequences.view(seq_id, db=cshub.db)["gate"]["reason"] == "go"
    assert qc_check.rejudge_pending(db=cshub.db) == 0


def test_a_rejudged_fail_is_a_fail(cshub, no_lem, alerts_seen):
    seq_id, sid = _no_verdict(cshub, fail="IBP")
    cshub.seed_limits()
    qc_check.reset_cache()
    assert qc_check.rejudge_pending(db=cshub.db) == 1
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is not None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "qc-failed"
    assert "qc-failed" in alerts_seen


def test_only_active_sequences(cshub, no_lem):
    seq_id, sid = _no_verdict(cshub)
    cs_store.sequences.update(seq_id, state="cancelled", db=cshub.db)
    cshub.seed_limits()
    qc_check.reset_cache()
    assert qc_check.rejudge_pending(db=cshub.db) == 0
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_rejudge.py -q`
Expected: FAIL with `AttributeError: module 'qc_check' has no attribute 'rejudge_pending'`.

- [ ] **Step 3: Implement** (append to `qc_check.py`)

```python
def _rejudge(db, now: datetime, v: dict) -> bool:
    iid = v["instrument_id"]
    specs = limits(iid, db=db, now=now)
    if specs is None:
        return False
    s = store.samples.get(v["sample_id"], db=db)
    rev = store.get_revision(v["sample_id"], v["revision"], db=db)
    if s is None or rev is None:
        return False
    inst = cs_store.cs_instrument.get(iid, db=db)
    tests = specs.targets.get(str(v["qc_name"]).casefold(), ())
    verdict = qc_gate.judge(_results(rev), v["qc_name"], specs,
                            cs_settings.qc_columns_for(inst["settings"], tests),
                            forms_for(iid, db=db), now)
    if verdict.outcome == "no-verdict":
        return False
    fail = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cur = cs_store.verdicts.first_for_sample(v["sample_id"], db=conn)
            if cur is None or cur["id"] != v["id"] or cur["outcome"] != "no-verdict":
                return False
            cs_store.verdicts.update(v["id"], outcome=verdict.outcome, reason=verdict.reason,
                                     cuts=[dict(c) for c in verdict.cuts],
                                     limits=_limits_record(specs), updated_at=iso(now), db=conn)
            store.instrument_events.add(conn, iid, "qc_verdict", by=QC_BY, detail={
                "sample_id": v["sample_id"], "revision": v["revision"],
                "outcome": verdict.outcome, "rejudged": True})
            if verdict.outcome == "fail":
                fail = _fail_in(conn, inst, s, verdict, now)
    _after_verdict(db, now, inst, s, verdict, False, fail)
    return True


def rejudge_pending(*, db=None, now=None) -> int:
    """Re-judge, in place, every first ``no-verdict`` of a run in an active
    sequence (the ticker calls it every 60 s); how many changed."""
    db = _db(db)
    now = utc_now(now)
    n = 0
    for v in cs_store.verdicts.no_verdict_in_active(db=db):
        try:
            if _rejudge(db, now, v):
                n += 1
        except Exception:  # noqa: BLE001 - one bad verdict never stops the others
            log.exception("qc_check: re-judging verdict %s failed", v.get("id"))
    return n
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_rejudge.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add qc_check.py tests/chemstation/test_qc_rejudge.py
git commit -m "v9 H: re-judge no-verdict QCs in place when LEM's limits return

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H20: QC only actions (calibrate, QC batch, end, requeue) and the QC view

**Files:**
- Modify: `qc_check.py`
- Test: `tests/chemstation/test_qc_only.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §11: QC-only runs go in front (in the order they were asked for), a
carrier sequence when none is active, QC batches, ending only after the
newest batch all passed, putting samples back, and the QC view."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence, qc_row  # noqa: F401

import cs_status
import cs_store
import qc_check
import store


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append((event, facts)))
    return seen


def _reason(fn, *a, **k):
    with pytest.raises(cs_status.Refused) as exc:
        fn(*a, **k)
    return exc.value.reason


def _waiting(v):
    return [r for r in sorted(v["runs"], key=lambda r: r["position"]) if r["state"] == "waiting"]


def test_the_actions_need_qc_only(cshub, no_lem):
    cshub.ready()
    assert _reason(qc_check.run_calibration, "gc2", blank_first=True, by="Ryan", db=cshub.db) == "not-on"
    assert _reason(qc_check.run_qc, "gc2", count=2, by="Ryan", db=cshub.db) == "not-on"
    assert _reason(qc_check.requeue, "gc2", sample_ids=None, by="Ryan", db=cshub.db) == "not-on"
    assert _reason(qc_check.end_qc_only, "gc2", by="Ryan", resume=True, db=cshub.db) == "not-on"


def test_calibration_with_no_active_sequence_makes_a_carrier(cshub, no_lem):
    cshub.ready()
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    v = qc_check.run_calibration("gc2", blank_first=True, by="Ryan", db=cshub.db)
    assert v["sequence"]["qc_only_carrier"] == 1 and v["sequence"]["state"] == "starting"
    assert [(r["name"], r["kind"], r["vial"], r["added_in_qc_only"]) for r in v["runs"]] == [
        ("Blank", "blank", 1, 1), ("CAL D2887", "cal", 100, 1)]
    assert [r["op"] for r in cs_store.requests.list_for("gc2", db=cshub.db)] == ["wake"]


def test_a_batch_goes_after_the_calibration(cshub, no_lem):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    qc_check.run_calibration("gc2", blank_first=False, by="Ryan", db=cshub.db)
    v = qc_check.run_qc("gc2", count=3, by="Ryan", db=cshub.db)
    assert v["sequence"]["id"] == seq_id
    assert [r["name"] for r in _waiting(v)] == ["CAL D2887", "AF26", "AF26", "AF26", "26-1183"]
    batches = {r["batch_id"] for r in _waiting(v) if r["kind"] == "qc"}
    assert len(batches) == 1 and None not in batches
    for count in (0, 11, True, "2"):
        with pytest.raises(cs_status.BadRequest):
            qc_check.run_qc("gc2", count=count, by="Ryan", db=cshub.db)


def _pass_runs(cshub, runs):
    for i, r in enumerate(runs):
        sid = cshub.final_sample("gc2", "AF26", f"2026-12-01 11:0{i}:00", qc_row())
        cs_store.runs.update(r["id"], state="ended", started_at=store.now_iso(),
                             ended_at=store.now_iso(), sample_id=sid, db=cshub.db)
        qc_check.on_final(sid, db=cshub.db)


def test_end_needs_the_newest_batch_all_passed(cshub, no_lem, alerts_seen):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="qc-failed", db=cshub.db)
    v = qc_check.run_qc("gc2", count=2, by="Ryan", db=cshub.db)
    assert _reason(qc_check.end_qc_only, "gc2", by="Ryan", resume=True, db=cshub.db) == "no-batch"
    batch = [r for r in _waiting(v) if r["kind"] == "qc"]
    _pass_runs(cshub, batch[:1])
    assert _reason(qc_check.end_qc_only, "gc2", by="Ryan",
                   resume=True, db=cshub.db) == "batch-not-passed"
    _pass_runs(cshub, batch[1:])
    out = qc_check.end_qc_only("gc2", by="Ryan (10.0.0.5)", resume=True, db=cshub.db)
    assert out["qc_only"] is None and out["qc_only_ended_at"]
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"
    assert ("qc-only-ended", {"instrument": "GC-2", "person": "Ryan"}) in alerts_seen


def test_end_and_stay_paused(cshub, no_lem):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="qc-failed", db=cshub.db)
    v = qc_check.run_qc("gc2", count=1, by="Ryan", db=cshub.db)
    _pass_runs(cshub, [r for r in _waiting(v) if r["kind"] == "qc"])
    qc_check.end_qc_only("gc2", by="Ryan", resume=False, db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"


def test_requeue_puts_samples_back_after_the_qc_only_runs(cshub, no_lem):
    cshub.ready()
    seq_id, (s0, af26, s2) = make_sequence(cshub.db, [
        {"name": "26-1183", "kind": "sample", "vial": 3}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1185", "kind": "sample", "vial": 13}])
    before = cshub.final_sample("gc2", "26-1183", "2026-12-01 09:30:00")
    cs_store.runs.update(s0, state="ended", sample_id=before, db=cshub.db)
    failed = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row(fail="FBP"))
    cs_store.runs.update(af26, state="ended", sample_id=failed, db=cshub.db)
    qc_check.on_final(failed, db=cshub.db)
    qc_check.run_qc("gc2", count=1, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        qc_check.requeue("gc2", sample_ids=[999999], by="Ryan", db=cshub.db)
    v = qc_check.requeue("gc2", sample_ids=None, by="Ryan", db=cshub.db)
    names = [(r["name"], r["vial"]) for r in _waiting(v)]
    assert names == [("AF26", 2), ("26-1183", 3), ("26-1185", 13)]
    assert _waiting(v)[1]["added_in_qc_only"] == 0


def test_the_qc_view(cshub, no_lem):
    cshub.ready()
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    out = qc_check.view("gc2", db=cshub.db)
    assert set(out) == {"instrument_id", "instrument_name", "qc_only", "qc_only_ended_at",
                        "verdicts", "failed", "samples_before_fail", "pairing", "ever_matched",
                        "limits", "batch", "cal_runs", "calibration"}
    assert out["qc_only"]["reason"] == "drift" and out["limits"]["qc_name"] == "AF26"
    assert all(out["ever_matched"].values())
    with pytest.raises(cs_status.NotFound):
        qc_check.view("nope", db=cshub.db)
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_only.py -q`
Expected: FAIL with `AttributeError: module 'qc_check' has no attribute 'run_calibration'`.

- [ ] **Step 3: Implement** — add `import secrets` and `from pathlib import Path` to `qc_check.py`'s imports, and append:

```python
# ── QC-only actions (spec §11) ──────────────────────────────────────────────

def _on_inst(conn, iid: str) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=conn)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    if inst.get("qc_only") is None:
        raise Refused("not-on", f"QC only is not on for {inst.get('name') or iid}.")
    return inst


def _qc_only_target(conn, inst: dict, by: str, now: datetime) -> tuple:
    """The active sequence, or a new QC-only carrier started the normal way."""
    seq = cs_store.sequences.active_for(inst["id"], db=conn)
    if seq is not None:
        return seq, False
    seq_id = cs_store.sequences.create(inst["id"], state="starting", by=by,
                                       method=inst["settings"].get("default_method"), carrier=True,
                                       at=iso(now), db=conn)
    cs_store.sequences.update(seq_id, started_at=iso(now), db=conn)
    store.instrument_events.add(conn, inst["id"], "sequence_started", by=by,
                                detail={"sequence_id": seq_id, "carrier": True})
    return cs_store.sequences.get(seq_id, db=conn), True


def _qc_only_insert(iid: str, *, by: str, db, build, detail: dict) -> dict:
    """Insert ``build(conn, inst)``'s rows at the QC-only place (Contract
    note 13) of the active sequence or a new carrier, in one transaction."""
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _on_inst(conn, iid)
            plan = build(conn, inst)
            seq, created = _qc_only_target(conn, inst, by, now)
            rows_now = cs_store.runs.list_for(seq["id"], db=conn)
            ids = sequences.insert_rows(conn, seq, inst, plan["rows"],
                                        position=sequences.qc_only_position(rows_now),
                                        added_in_qc_only=plan["qc_only_runs"],
                                        reuse_same_name=plan["reuse"])
            store.instrument_events.add(conn, iid, "sequence_edited", by=by,
                                        detail=dict(detail, sequence_id=seq["id"], inserted=ids))
    if created:
        sequences.wake_agent(iid, by, db)
    live.publish("sequence", {"instrument_id": iid})
    live.publish("qc", {"instrument_id": iid})
    return sequences.view(seq["id"], db=db, now=now)


def run_calibration(iid: str, *, blank_first: Any, by: str, db=None) -> dict:
    """A Blank (if ``blank_first``) and a CAL run on ``cal_vial`` named ``cal_name``."""
    if not isinstance(blank_first, bool):
        raise BadRequest("blank_first must be true or false")

    def build(conn, inst):
        cal = inst["settings"].get("cal_name")
        if not cal:
            raise Refused("no-cal-name", "Set the CAL name on the run setup page first.")
        rows = ([{"name": "Blank", "kind": "blank", "vial": None}] if blank_first else [])
        rows.append({"name": cal, "kind": "cal", "vial": None})
        return {"rows": rows, "qc_only_runs": True, "reuse": False}
    return _qc_only_insert(iid, by=by, db=db, build=build,
                           detail={"qc_only": "calibration", "blank_first": blank_first})


def run_qc(iid: str, *, count: Any, by: str, db=None) -> dict:
    """``count`` (1-10) QC runs of LEM's QC sample, one new ``batch_id``."""
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10:
        raise BadRequest("count must be a whole number from 1 to 10")
    batch = secrets.token_hex(6)

    def build(conn, inst):
        specs = limits(iid, db=conn, fetch=False)
        if specs is None or not specs.targets:
            raise Refused("no-qc-name", "LEM names no QC sample for this GC yet; check its LEM "
                                        "machine on the instrument page.")
        name = specs.names.get(next(iter(specs.targets)))
        return {"rows": [{"name": name, "kind": "qc", "vial": None, "batch_id": batch}
                         for _ in range(count)], "qc_only_runs": True, "reuse": False}
    return _qc_only_insert(iid, by=by, db=db, build=build,
                           detail={"qc_only": "qc-batch", "count": count, "batch_id": batch})


def _latest_fail(conn, iid: str) -> Optional[dict]:
    return next((v for v in cs_store.verdicts.list_for(iid, limit=50, db=conn)
                 if v.get("first") and v["outcome"] == "fail"), None)


def requeue(iid: str, *, sample_ids: Any, by: str, db=None) -> dict:
    """"Put back in the queue": copies of the samples that ran before the
    failed QC (or the chosen ones) after the QC-only runs; each reuses its
    original vial when no other name holds it."""
    if sample_ids is not None and (not isinstance(sample_ids, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in sample_ids)):
        raise BadRequest("sample_ids must be a list of sample ids, or null for all")

    def build(conn, inst):
        failed = _latest_fail(conn, iid)
        if failed is None:
            raise Refused("no-failed-qc", "There is no failed QC to put samples back from.")
        before = samples_before_fail(iid, failed, db=conn)
        if sample_ids is not None:
            known = {x["sample_id"] for x in before}
            if not set(sample_ids) <= known:
                raise BadRequest("only samples that ran before the failed QC can be put back")
            before = [x for x in before if x["sample_id"] in set(sample_ids)]
        rows = []
        for x in before:
            if not cs_rules.valid_sample_name(x["lab_id"]):
                continue
            run = cs_store.runs.by_sample(x["sample_id"], db=conn)
            rows.append({"name": x["lab_id"], "kind": "sample", "vial": run["vial"] if run else None,
                         "note": f"put back after a failed QC (sample {x['sample_id']})"})
        if not rows:
            raise Refused("nothing", "No sample that ran before the failed QC can be put back.")
        return {"rows": rows, "qc_only_runs": False, "reuse": True}
    return _qc_only_insert(iid, by=by, db=db, build=build, detail={"qc_only": "requeue"})


def _newest_batch(conn, iid: str, since: Optional[str]) -> list:
    """The runs of the batch of the most recently started QC run since QC only
    began (that run alone when it has no batch), "no result" reruns left out."""
    start = parse_iso(since)
    qc_runs = []
    for s in cs_store.sequences.list_for(iid, states=None, limit=20, db=conn):
        qc_runs += [r for r in cs_store.runs.list_for(s["id"], db=conn)
                    if r["kind"] == "qc" and r["state"] != "removed"
                    and r.get("resolution") != "rerun-qc"]
    started = [r for r in qc_runs if parse_iso(r.get("started_at")) is not None
               and (start is None or parse_iso(r["started_at"]) >= start)]
    if not started:
        return []
    newest = max(started, key=lambda r: parse_iso(r["started_at"]))
    if newest.get("batch_id") is None:
        return [newest]
    return [r for r in qc_runs if r.get("batch_id") == newest["batch_id"]]


def end_qc_only(iid: str, *, by: str, resume: Any, db=None) -> dict:
    """Only a person ends QC only, and only when the newest batch has every
    run passed and none waiting or in flight (spec §11); ``resume`` resumes
    the paused sequence."""
    if not isinstance(resume, bool):
        raise BadRequest("resume must be true or false")
    db = _db(db)
    now = utc_now()
    resumed = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _on_inst(conn, iid)
            name = inst.get("name") or iid
            batch = _newest_batch(conn, iid, inst["qc_only"]["since"])
            if not batch:
                raise Refused("no-batch", f"Run a QC batch on {name} first: QC only ends only when "
                                          f"every QC in the newest batch passed.")
            bad = [r for r in batch if r["state"] != "ended" or (
                (cs_store.verdicts.first_for_run(r["id"], db=conn) or {}).get("outcome") != "pass")]
            if bad:
                raise Refused("batch-not-passed", f"{len(bad)} QC run(s) in the newest batch have "
                                                  f"not passed yet.")
            cs_store.cs_instrument.end_qc_only(iid, at=iso(now), db=conn)
            store.instrument_events.add(conn, iid, "qc_only_ended", by=by, detail={
                "resume": resume, "batch_id": batch[0].get("batch_id")})
            seq = cs_store.sequences.active_for(iid, db=conn)
            if resume and seq is not None and seq["state"] == "paused":
                cs_store.sequences.update(seq["id"], state="running" if seq.get("first_ask_at")
                                          else "starting", paused_at=None, paused_by=None,
                                          pause_reason=None, db=conn)
                store.instrument_events.add(conn, iid, "sequence_resumed", by=by,
                                            detail={"sequence_id": seq["id"], "after": "qc-only"})
                resumed = seq["id"]
    live.publish("qc", {"instrument_id": iid})
    live.publish("sequence", {"instrument_id": iid})
    cs_status.note_live(iid, qc_only=False)
    person = by.rsplit(" (", 1)[0] if by.endswith(")") else by
    cs_status.alert(iid, "qc-only-ended", {"instrument": name, "person": person}, db=db, now=now)
    if resumed is not None:
        sequences.wake_agent(iid, by, db)
    return view(iid, db=db, now=now)


# ── the QC view (GET /api/instruments/<id>/qc) ──────────────────────────────

def _brief(v: Optional[dict]) -> Optional[dict]:
    if not v:
        return None
    return {"id": v["id"], "sample_id": v["sample_id"], "revision": v["revision"],
            "run_id": v.get("run_id"), "qc_name": v["qc_name"], "injection_dt": v["injection_dt"],
            "outcome": v["outcome"], "reason": v.get("reason"), "cuts": v.get("cuts"),
            "first": bool(v.get("first")), "at": v.get("at")}


def _batch_view(conn, iid: str, since: Optional[str]) -> list:
    out = []
    for r in _newest_batch(conn, iid, since):
        rev = store.get_revision(r["sample_id"], db=conn) if r.get("sample_id") else None
        cal = _results_of(rev.get("calibration_used")) if rev else None
        out.append({"run_id": r["id"], "state": r["state"], "vial": r["vial"],
                    "batch_id": r.get("batch_id"),
                    "verdict": _brief(cs_store.verdicts.first_for_run(r["id"], db=conn)),
                    "calibration": Path(str(cal["cdf"])).name if cal and cal.get("cdf") else None,
                    "corrections": _results_of(rev.get("corrections_used")) if rev else None})
    return out


def _cal_runs(conn, iid: str, since: Optional[str]) -> list:
    start = parse_iso(since)
    out = []
    for s in cs_store.sequences.list_for(iid, states=None, limit=20, db=conn):
        for r in cs_store.runs.list_for(s["id"], db=conn):
            began = parse_iso(r.get("started_at"))
            if r["kind"] != "cal" or not r.get("added_in_qc_only") or r["state"] == "removed":
                continue
            if began is not None and start is not None and began < start:
                continue
            sid = r.get("sample_id")
            out.append({"run_id": r["id"], "state": r["state"], "started_at": r.get("started_at"),
                        "sample_id": sid, "open_url": (f"/calibration?instrument={iid}&sample={sid}"
                                                       if sid else None)})
    return out


def view(iid: str, *, db=None, now=None) -> dict:
    db = _db(db)
    now = utc_now(now)
    inst = cs_store.cs_instrument.get(iid, db=db)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    specs = limits(iid, db=db, now=now)
    pairs = pairing(iid, db=db, now=now)
    qc_cf = next(iter(specs.targets), None) if specs is not None and specs.targets else None
    tests = list(specs.targets[qc_cf]) if qc_cf else []
    on = inst.get("qc_only")
    with store.connection(db) as conn:
        failed = _latest_fail(conn, iid) if on else None
        before = samples_before_fail(iid, failed, db=conn) if failed else []
        batch = _batch_view(conn, iid, on["since"]) if on else []
        cal_runs = _cal_runs(conn, iid, on["since"]) if on else []
    saved = store.instrument_events.latest_by_kind(iid, db=db).get("calibration_saved")
    row = store.instruments.get(iid, db=db) or {}
    return {
        "instrument_id": iid, "instrument_name": inst.get("name") or iid, "qc_only": on,
        "qc_only_ended_at": inst.get("qc_only_ended_at"),
        "verdicts": [_brief(v) for v in cs_store.verdicts.list_for(iid, limit=20, db=db)],
        "failed": _brief(failed), "samples_before_fail": before, "pairing": pairs,
        "ever_matched": ever_matched(iid, tests, db=db),
        "limits": None if specs is None else {
            "uid": specs.uid, "fetched_at": iso(specs.fetched_at),
            "age_minutes": round((now - specs.fetched_at).total_seconds() / 60, 1),
            "qc_name": specs.names.get(qc_cf) if qc_cf else None, "tests": tests},
        "batch": batch, "cal_runs": cal_runs,
        "calibration": {"cdf": Path(str(row["calibration_cdf"])).name
                        if row.get("calibration_cdf") else None,
                        "saved_by": (saved or {}).get("by"), "saved_at": (saved or {}).get("at")},
    }
```

Also add `import cs_rules` to `qc_check.py`'s imports (used by `requeue`).

- [ ] **Step 4: Run it to pass (and every qc_check test)**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_qc_only.py tests/chemstation/test_qc_verdict.py tests/chemstation/test_qc_rejudge.py tests/chemstation/test_qc_limits.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add qc_check.py tests/chemstation/test_qc_only.py
git commit -m "v9 H: QC only actions (calibrate, QC batch, end, requeue) and the QC view

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H21: `sequences.tick`

**Files:**
- Modify: `sequences.py`
- Test: `tests/chemstation/test_sequences_tick.py`

- [ ] **Step 1: Write the failing test**

```python
"""Contract §6 tick: requests expire; starting > 2 min without a first ask goes
back to the draft (or is cancelled); QC result late and agent offline alert
once (the offline alert names the lease); ChemStation down alerts; the trial
ends by itself; a settled sequence finishes."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import METHOD, OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import alerts
import cs_control
import cs_status
import cs_store
import sequences
import store


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)
    monkeypatch.setattr(sequences, "_notify", lambda level, msg: None)


def _outbox(db, event):
    with store.connection(db) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alert_outbox WHERE event=?", (event,))]


def _silence(cshub, minutes=10):
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=minutes)),))


def test_requests_expire(cshub):
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db, now=utcnow() - timedelta(minutes=5))
    assert sequences.tick(db=cshub.db)["expired"] == 1


def test_a_start_with_no_answer_goes_back_to_the_draft(cshub):
    cshub.ready()
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    v = sequences.start("gc2", by="Ryan", db=cshub.db)
    out = sequences.tick(db=cshub.db, now=utcnow() + timedelta(minutes=3))
    assert out["reverted"] == 1
    seq = cs_store.sequences.get(v["sequence"]["id"], db=cshub.db)
    assert seq["state"] == "draft" and seq["pause_reason"] == "no-answer"


def test_with_a_draft_already_there_it_is_cancelled(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}],
                              state="starting", first_ask=False)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    sequences.tick(db=cshub.db, now=utcnow() + timedelta(minutes=3))
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "cancelled"


def test_qc_late_alerts_once(cshub):
    cshub.ready()
    seq_id, (qc, _s) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1183", "kind": "sample", "vial": 3}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000888",
                         ended_at=store._ts(utcnow() - timedelta(minutes=25)), db=cshub.db)
    sequences.tick(db=cshub.db)
    sequences.tick(db=cshub.db)
    rows = _outbox(cshub.db, "qc-late")
    assert len(rows) == 1 and rows[0]["dedupe_key"] == f"qc-late:{qc}"


def test_agent_offline_alerts_once_and_names_the_lease(cshub, monkeypatch):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, [
        {"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "AF26", "kind": "qc", "vial": 2}])
    sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)
    _silence(cshub)
    seen = []
    real = cs_status.alert
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts)) or real(iid, event, facts, **k))
    sequences.tick(db=cshub.db)
    sequences.tick(db=cshub.db)
    assert len(_outbox(cshub.db, "agent-offline")) == 1
    facts = next(f for e, f in seen if e == "agent-offline")
    assert facts["vial"] == 2 and facts["runs"] == 2 and facts["reason_code"] == "agent-offline"


def test_chemstation_down_alerts(cshub):
    cshub.ready()
    make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cshub.heartbeat(block=dict(OK_BLOCK, bridge="no-chemstation"))
    sequences.tick(db=cshub.db)
    assert len(_outbox(cshub.db, "agent-offline")) == 1


def test_the_trial_ends_by_itself(cshub):
    cs_store.cs_instrument.set_trial("gc2", store._ts(utcnow() - timedelta(minutes=1)), "Ryan",
                                     db=cshub.db)
    assert sequences.tick(db=cshub.db)["trials_ended"] == 1
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["trial_until"] is None


def test_a_settled_sequence_finishes(cshub):
    cshub.ready()
    seq_id, (blank,) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cs_store.runs.update(blank, state="ended", db=cshub.db)
    assert sequences.tick(db=cshub.db)["finished"] == 1
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    assert len(_outbox(cshub.db, "sequence-finished")) == 1
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_tick.py -q`
Expected: FAIL with `AttributeError: module 'sequences' has no attribute '_notify'`.

- [ ] **Step 3: Implement** (append to `sequences.py`)

```python
# ── tick (cs_ticker, every 15 s) ────────────────────────────────────────────

STARTING_TIMEOUT = timedelta(minutes=2)
NO_ANSWER = ("{name}: the sequence did not start: the GC PC didn't answer within 2 minutes. "
             "Nothing ran; it is back in the draft.")


def _notify(level: str, message: str) -> None:
    try:
        import notifications
        notifications.get_store().add(level, message)
    except Exception:  # noqa: BLE001
        log.exception("sequences: notification failed")


def _agent_last_seen(conn, iid: str) -> Optional[str]:
    row = conn.execute("SELECT last_seen FROM agents WHERE instrument_id=?", (iid,)).fetchone()
    return row[0] if row else None


def _tick_trial(db, inst: dict, now: datetime, out: dict) -> None:
    until = parse_iso(inst.get("trial_until"))
    if until is None or until > now:
        return
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cs_store.cs_instrument.set_trial(inst["id"], None, None, db=conn)
            store.instrument_events.add(conn, inst["id"], "cs_trial", by=HUB_BY,
                                        detail={"ended": "expired"})
    out["trials_ended"] += 1
    live.publish("instrument", {"instrument_id": inst["id"]})


def _tick_starting(db, inst: dict, seq: dict, now: datetime, out: dict) -> bool:
    began = parse_iso(seq.get("started_at"))
    if (seq["state"] != "starting" or seq.get("first_ask_at") is not None or began is None
            or now - began < STARTING_TIMEOUT):
        return False
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cur = cs_store.sequences.get(seq["id"], db=conn)
            if cur["state"] != "starting" or cur.get("first_ask_at") is not None:
                return False
            if cur.get("qc_only_carrier") or cs_store.sequences.draft_for(inst["id"], db=conn):
                cs_store.sequences.update(seq["id"], state="cancelled", ended_at=iso(now),
                                          pause_reason="no-answer", db=conn)
                store.instrument_events.add(conn, inst["id"], "sequence_cancelled", by=HUB_BY,
                                            detail={"sequence_id": seq["id"], "reason": "no-answer"})
            else:
                cs_store.sequences.update(seq["id"], state="draft", started_at=None,
                                          pause_reason="no-answer", db=conn)
                store.instrument_events.add(conn, inst["id"], "sequence_edited", by=HUB_BY,
                                            detail={"sequence_id": seq["id"], "reverted": "no-answer"})
    out["reverted"] += 1
    _notify("warning", NO_ANSWER.format(name=_name(inst)))
    _published(inst["id"])
    return True


def _tick_alerts(db, inst: dict, seq: dict, now: datetime, out: dict) -> None:
    iid, name = inst["id"], _name(inst)
    with store.connection(db) as conn:
        rows = cs_store.runs.list_for(seq["id"], db=conn)
        late = []
        for r in rows:
            ended = parse_iso(r.get("ended_at"))
            if (r["kind"] == "qc" and r["state"] == "ended" and r.get("resolution") is None
                    and ended is not None
                    and now - ended > timedelta(minutes=inst["settings"]["verdict_minutes"])
                    and cs_store.verdicts.first_for_run(r["id"], db=conn) is None):
                late.append(r)
        last_seen = _agent_last_seen(conn, iid)
        lease = lease_view(seq, rows, agent_live=False, now=now)
    block, _seen = cs_store.agent_cs.get(iid, db=db)
    for r in late:
        if cs_status.alert(iid, "qc-late", {"instrument": name,
                                            "minutes": inst["settings"]["verdict_minutes"]},
                           dedupe_key=f"qc-late:{r['id']}", db=db, now=now) is not None:
            out["late"] += 1
    is_live, age = live.agent_liveness(last_seen, now.timestamp())
    if not is_live:
        facts = {"instrument": name, "minutes": (age or 0) // 60, "reason_code": "agent-offline"}
        if lease is not None:
            facts.update(vial=lease["through_vial"], runs=len(lease["run_ids"]))
        if cs_status.alert(iid, "agent-offline", facts, dedupe_key=f"agent-offline:{iid}:{last_seen}",
                           db=db, now=now) is not None:
            out["offline"] += 1
    elif block is not None and block.get("bridge") != "ok":
        if cs_status.alert(iid, "agent-offline", {"instrument": name, "state": block.get("bridge"),
                                                  "reason_code": "agent-offline"},
                           dedupe_key=f"cs-down:{iid}:{seq['id']}", db=db, now=now) is not None:
            out["offline"] += 1


def _tick_finish(db, inst: dict, seq: dict, now: datetime, out: dict) -> None:
    with store.connection(db) as conn:
        with store.write_txn(conn):
            done = _maybe_finish(conn, seq, now)
            runs = _ran_count(cs_store.runs.list_for(seq["id"], db=conn)) if done else 0
    if done:
        out["finished"] += 1
        cs_status.alert(inst["id"], "sequence-finished", {"instrument": _name(inst), "runs": runs},
                        db=db, now=now)
        _published(inst["id"])


def tick(*, db=None, now=None) -> dict:
    """The ticker's pass: request expiry, the 2-minute start timeout, QC
    result late, agent/ChemStation offline, trial expiry, finishing."""
    db = _db(db)
    now = utc_now(now)
    out = {"expired": cs_control.expire_due(db=db, now=now), "reverted": 0, "late": 0,
           "offline": 0, "trials_ended": 0, "finished": 0}
    for row in store.instruments.list(db=db):
        try:
            inst = cs_store.cs_instrument.get(row["id"], db=db)
            if inst is None:
                continue
            _tick_trial(db, inst, now, out)
            seq = cs_store.sequences.active_for(row["id"], db=db)
            if seq is None or _tick_starting(db, inst, seq, now, out):
                continue
            _tick_alerts(db, inst, seq, now, out)
            _tick_finish(db, inst, seq, now, out)
        except Exception:  # noqa: BLE001 - one GC never stops the others
            log.exception("sequences: tick for %s failed", row["id"])
    return out
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_tick.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences.py tests/chemstation/test_sequences_tick.py
git commit -m "v9 H: sequences.tick (start timeout, QC late, agent/ChemStation offline with the lease, trial, finish)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H22: `labvision` and the `labvision_url` setting

**Files:**
- Create: `labvision.py`
- Modify: `settings.py` (`DEFAULTS`, `ADMIN_KEYS`), `static/js/settings_logic.js` (`ADMIN_KEYS` mirror), `templates/settings.html` (`settings_logic.js?v=2` → `?v=3`), `app.py` (`api_save_settings`), `tests/conftest.py`, `tests/bootapp.py`
- Test: `tests/chemstation/test_labvision.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §15 LabVision: a day's D2887 samples, server-side and read-only, 8 s
deadline, 60 s cache, one plain error sentence; already-run Lab IDs marked;
customers never passed on. Against a local stub (LABVISION_URL)."""
from __future__ import annotations

import json
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lane_h_helpers import cshub  # noqa: F401

import labvision
import settings as settings_mod

ROOT = Path(__file__).resolve().parent.parent.parent
BODY = {"samples": [{"lab_id": "26-1183", "tests": ["D2887"], "customer": "Acme Fuels"},
                    {"lab_id": "26-1184", "tests": [{"name": "D2887"}]},
                    {"lab_id": "bad'id", "tests": ["D2887"]}, {"lab_id": "26-1183"}]}


class LabVision:
    def __init__(self):
        self.mode, self.delay, self.hits = "good", 0.0, []
        lv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                lv.hits.append((self.path, self.headers))
                if lv.delay:
                    time.sleep(lv.delay)
                code, data = {"good": (200, json.dumps(BODY).encode()),
                              "401": (401, b'{"error": "sign in"}'),
                              "500": (500, b"boom"), "notjson": (200, b"<html>")}[lv.mode]
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def lv(monkeypatch):
    s = LabVision()
    monkeypatch.setenv("LABVISION_URL", s.url)
    labvision.reset_cache()
    yield s
    s.close()


DAY = date(2026, 12, 1)


def test_a_days_samples(cshub, lv):
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out["source"] == "live" and "error" not in out
    assert out["samples"] == [{"lab_id": "26-1183", "tests": ["D2887"], "already_run": None},
                              {"lab_id": "26-1184", "tests": ["D2887"], "already_run": None}]
    assert "Acme" not in json.dumps(out)
    path, headers = lv.hits[0]
    assert path == "/api/samples?start=2026-12-01&end=2026-12-01&test=D2887"
    assert headers["User-Agent"].startswith("gc-hub/")


def test_already_run_is_marked(cshub, lv):
    cshub.final_sample("gc1", "26-1183", "2026-11-30 10:00:00")
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out["samples"][0]["already_run"].startswith("Ran on ")
    assert out["samples"][1]["already_run"] is None


def test_cached_for_60_seconds(cshub, lv, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db)
    labvision.samples_for_date(DAY, db=cshub.db)
    assert len(lv.hits) == 1
    clock[0] += 61
    labvision.samples_for_date(DAY, db=cshub.db)
    assert len(lv.hits) == 2


def test_a_failure_keeps_the_last_answer(cshub, lv, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db)
    lv.mode, clock[0] = "500", clock[0] + 61
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out["source"] == "cached" and len(out["samples"]) == 2
    assert out["error"] == labvision.ERR_UNREACHABLE


@pytest.mark.parametrize("mode,error", [("401", "ERR_SIGN_IN"), ("500", "ERR_UNREACHABLE"),
                                        ("notjson", "ERR_UNREADABLE")])
def test_the_error_sentence(cshub, lv, mode, error):
    lv.mode = mode
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out == {"samples": [], "source": "unavailable", "error": getattr(labvision, error)}
    assert "127.0.0.1" not in out["error"]


def test_the_deadline(cshub, lv, monkeypatch):
    monkeypatch.setattr(labvision, "TIMEOUT_SECONDS", 0.5)
    lv.delay = 3.0
    t0 = time.monotonic()
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert time.monotonic() - t0 < 2.0 and out["error"] == labvision.ERR_UNREACHABLE


def test_resolve_url():
    assert labvision.resolve_url({}, env={"LABVISION_URL": "http://lv.lab:8080"}) == "http://lv.lab:8080"
    assert labvision.resolve_url({"labvision_url": "http://127.0.0.1:1"}, env={}) == labvision.DEFAULT_URL
    assert labvision.resolve_url({"labvision_url": "https://lv2.example"}, env={}) == "https://lv2.example"


def test_the_setting():
    assert settings_mod.DEFAULTS["labvision_url"] == "https://labvision.asaplabs.net"
    assert "labvision_url" in settings_mod.ADMIN_KEYS
    assert "labvision_url" not in settings_mod.OPERATOR_KEYS
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '"labvision_url" in changed and not lem_machines.valid_setting_url' in src
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_labvision.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'labvision'`.

- [ ] **Step 3: Write `labvision.py`**

```python
"""labvision.py: a day's D2887 samples from LabVision for the sequence
builder's "From LabVision" list (v9; spec §7, §15). Read-only, server-side:
``GET <labvision_url>/api/samples?start=D&end=D&test=<each D2887 test>``
through ``lem_machines.fetch_json`` (no proxy, no redirects, 8 s hard
deadline, 1 MB, ``User-Agent: gc-hub/<version>``), 60 s cache per day, the
last answer kept when LabVision fails. ``LABVISION_URL`` (environment) wins
over the ``labvision_url`` setting (admin, not this machine); tests point it
at a stub. Only Lab IDs and test names are passed on (no customers)."""
from __future__ import annotations

import logging
import os
import threading
import time
import urllib.error
import urllib.parse
from datetime import date
from typing import Any, Callable, Mapping, Optional

import admin_auth
import cs_rules
import lem_machines
import store
from cs_status import BadRequest

log = logging.getLogger("labvision")

DEFAULT_URL = "https://labvision.asaplabs.net"
ENV_VAR = "LABVISION_URL"
PATH = "/api/samples"
D2887_TESTS = ("D2887",)          # spec §21 q6: LabVision's D2887 test names (phase 0)
TIMEOUT_SECONDS = 8
CACHE_SECONDS = 60
MAX_SAMPLES = 1000
ERR_UNREACHABLE = "LabVision could not be reached."
ERR_UNREADABLE = "LabVision's answer could not be read."
ERR_SIGN_IN = "LabVision asked for a sign-in, so the hub can't list its samples yet."
_LAB_KEYS = ("lab_id", "labId", "sample_id", "sampleId", "id")

_lock = threading.Lock()
_cache: dict = {}          # (url, day) -> (monotonic, samples)
_clock: Callable[[], float] = time.monotonic


def reset_cache() -> None:
    """Tests only."""
    with _lock:
        _cache.clear()


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def resolve_url(conf: Optional[Mapping] = None, env: Optional[Mapping] = None) -> str:
    env = os.environ if env is None else env
    value = env.get(ENV_VAR)
    if value and lem_machines.valid_url(value):
        return value
    setting = (conf or {}).get("labvision_url")
    if setting and lem_machines.valid_setting_url(setting):
        return setting
    if value or setting:
        log.warning("Ignoring an invalid LabVision address (expected http(s)://host[:port])")
    return DEFAULT_URL


def normalise(payload: Any) -> list:
    """``[{lab_id, tests}]`` from LabVision's answer (a list, or ``samples`` /
    ``data``); a Lab ID ChemStation would refuse, or a repeat, is left out."""
    items = payload if isinstance(payload, list) else (
        payload.get("samples", payload.get("data")) if isinstance(payload, dict) else None)
    if not isinstance(items, list):
        raise lem_machines.Unreadable("no sample list")
    out, seen = [], set()
    for it in items:
        if len(out) >= MAX_SAMPLES:
            break
        if not isinstance(it, dict):
            continue
        lab = next((it[k] for k in _LAB_KEYS
                    if isinstance(it.get(k), (str, int)) and not isinstance(it.get(k), bool)), None)
        lab = str(lab).strip() if lab is not None else ""
        if not cs_rules.valid_sample_name(lab) or lab.casefold() in seen:
            continue
        seen.add(lab.casefold())
        tests = []
        for t in it.get("tests") or []:
            name = t if isinstance(t, str) else (
                (t.get("name") or t.get("test") or t.get("test_name")) if isinstance(t, dict) else None)
            if isinstance(name, str) and name.strip():
                tests.append(name.strip()[:200])
        out.append({"lab_id": lab, "tests": tests[:20]})
    return out


def _fetch(url: str) -> Any:
    return lem_machines.fetch_json(url, timeout=TIMEOUT_SECONDS)


def _annotate(samples: list, db) -> list:
    """Each sample with ``already_run``: "Ran on GC-1 2026-11-30" when the hub
    has a final run of that Lab ID (any instrument), else None."""
    import sequences
    with store.connection(db) as conn:
        ran = sequences.already_run(conn, [s["lab_id"] for s in samples])
    return [dict(s, already_run=ran.get(s["lab_id"])) for s in samples]


def samples_for_date(day: date, *, db=None, now=None, fetch: Optional[Callable] = None) -> dict:
    """``{"samples": [...], "source": live|cached|unavailable, "error"?}``."""
    if not isinstance(day, date):
        raise BadRequest("date must be YYYY-MM-DD")
    import settings
    db = _db(db)
    base = resolve_url(settings.load_settings())
    key = (base, day.isoformat())
    with _lock:
        hit = _cache.get(key)
    if hit is not None and _clock() - hit[0] <= CACHE_SECONDS:
        return {"samples": _annotate(hit[1], db), "source": "live"}
    query = urllib.parse.urlencode([("start", day.isoformat()), ("end", day.isoformat())]
                                   + [("test", t) for t in D2887_TESTS])
    error = None
    try:
        samples = normalise((fetch or _fetch)(f"{base}{PATH}?{query}"))
    except urllib.error.HTTPError as exc:
        error = ERR_SIGN_IN if exc.code in (401, 403) else ERR_UNREACHABLE
    except lem_machines.Unreadable:
        error = ERR_UNREADABLE
    except Exception as exc:  # noqa: BLE001 - network, deadline
        log.warning("LabVision samples for %s failed: %s", day, type(exc).__name__)
        error = ERR_UNREACHABLE
    if error is None:
        with _lock:
            _cache[key] = (_clock(), samples)
        return {"samples": _annotate(samples, db), "source": "live"}
    if hit is not None:
        return {"samples": _annotate(hit[1], db), "source": "cached", "error": error}
    return {"samples": [], "source": "unavailable", "error": error}
```

- [ ] **Step 4: The setting, its mirror, and the env for tests**

In `settings.py`, in `DEFAULTS`, after the `"lem_url": "https://lem.asaplabs.net",` line add:

```python
    # v9: the sequence builder's "From LabVision" list (labvision.py; read-only
    # GET <labvision_url>/api/samples). A bare http(s)://host[:port]; the
    # LABVISION_URL environment variable wins.
    "labvision_url": "https://labvision.asaplabs.net",
```

and in `ADMIN_KEYS` replace:

```python
    "lem_url",
)
```

with:

```python
    "lem_url",
    "labvision_url",       # v9: fetched server-side too (validated in app.api_save_settings)
)
```

In `static/js/settings_logic.js` replace `'analysis_spike_max_fwhm_min', 'analysis_spike_min_dominance', 'lem_url'];` with `'analysis_spike_max_fwhm_min', 'analysis_spike_min_dominance', 'lem_url', 'labvision_url'];`. In `templates/settings.html` replace `js/settings_logic.js') }}?v=2` with `js/settings_logic.js') }}?v=3`.

In `app.py`, function `api_save_settings`, after:

```python
        if "lem_url" in changed and not lem_machines.valid_setting_url(changed["lem_url"]):
            return _error("lem_url must be http(s)://host or http(s)://host:port "
                          "(no path), and not this machine or a link-local address", 400)
```

add:

```python
        if "labvision_url" in changed and not lem_machines.valid_setting_url(changed["labvision_url"]):
            return _error("labvision_url must be http(s)://host or http(s)://host:port "
                          "(no path), and not this machine or a link-local address", 400)
```

In `tests/conftest.py`, after `os.environ["LEM_URL"] = LEM_OFFLINE_URL` add:

```python
# v9: nor LabVision's sample list (LABVISION_URL wins over labvision_url).
os.environ["LABVISION_URL"] = LEM_OFFLINE_URL
```

In `tests/bootapp.py`, function `child_env`, after `env["LABCORE_URL"] = "http://127.0.0.1:9"   # never the real LabCore (tests use a stub)` add:

```python
    env["LABVISION_URL"] = "http://127.0.0.1:9"  # nor the real LabVision (v9)
```

- [ ] **Step 5: Run it to pass, plus the settings page pins**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_labvision.py tests/test_results_settings_pages.py tests/test_settings.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add labvision.py settings.py static/js/settings_logic.js templates/settings.html app.py tests/conftest.py tests/bootapp.py tests/chemstation/test_labvision.py
git commit -m "v9 H: LabVision day list (8 s, 60 s cache, plain errors) and the labvision_url setting

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H23: `chemstation_api` (the agent Blueprint)

**Files:**
- Create: `chemstation_api.py`
- Test: `tests/chemstation/test_agent_routes_auth.py`, `tests/chemstation/test_chemstation_api.py`

- [ ] **Step 1: Write the failing tests**

`tests/chemstation/test_agent_routes_auth.py`:

```python
"""Master §7: every route under /api/agent/chemstation/ checks the agent's
token itself: no token 401, a bad token 401, a disabled instrument 403, and
another instrument's sequence, run or request 404."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import chemstation_api  # noqa: E402
import cs_control  # noqa: E402

PREFIX = "/api/agent/chemstation/"


@pytest.fixture()
def env(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(chemstation_api.bp)
    seq_id, (run_id,) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    routes = [("POST", PREFIX + "events", {"events": []}),
              ("POST", PREFIX + "inventory", {"methods": []}),
              ("GET", PREFIX + "control?wait=1", None),
              ("POST", PREFIX + f"control/{req['id']}", {"state": "accepted"}),
              ("POST", PREFIX + f"sequences/{seq_id}/next", {"restarted": False, "status": None}),
              ("POST", PREFIX + f"runs/{run_id}", {"state": "started", "data_file": "GC2_R000001"})]
    return app.test_client(), cshub, routes


def _call(client, method, path, body, token):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if method == "GET":
        return client.get(path, headers=headers)
    return client.post(path, json=body, headers=headers)


@pytest.mark.parametrize("i", range(6))
def test_no_token_bad_token_and_disabled(env, i):
    client, cshub, routes = env
    method, path, body = routes[i]
    assert _call(client, method, path, body, None).status_code == 401
    assert _call(client, method, path, body, "not-a-token").status_code == 401
    assert _call(client, method, path, body, cshub.tokens["gc3"]).status_code == 403


@pytest.mark.parametrize("i", [3, 4, 5])
def test_another_instruments_ids_are_404(env, i):
    client, cshub, routes = env
    method, path, body = routes[i]
    assert _call(client, method, path, body, cshub.tokens["gc1"]).status_code == 404


def test_every_route_is_under_the_prefix(env):
    client, _cshub, _routes = env
    rules = [r.rule for r in client.application.url_map.iter_rules() if r.endpoint != "static"]
    assert len(rules) == 6 and all(r.startswith(PREFIX) for r in rules)
```

`tests/chemstation/test_chemstation_api.py`:

```python
"""Contract §5 over HTTP (bare Flask): events, inventory, the long-poll, request
reports, /next and run reports; size caps; JSON only; no-store."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, METHOD, cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import chemstation_api  # noqa: E402
import cs_control  # noqa: E402
import cs_store  # noqa: E402

P = "/api/agent/chemstation/"


@pytest.fixture()
def api(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(chemstation_api.bp)
    client = app.test_client()
    h = {"Authorization": f"Bearer {cshub.tokens['gc2']}"}

    def post(path, body=None, data=None, **kw):
        if data is not None:
            return client.post(P + path, data=data, headers=dict(h, **{"Content-Type": "application/json"}))
        return client.post(P + path, json=body, headers=h)
    return client, post, h


def _ev(seq):
    return {"seq": seq, "at": "2026-12-01T10:00:00", "kind": "state", "from": "STANDBY",
            "to": "PRERUN", "method": METHOD, "data_file": None, "detail": None}


def test_events(api, cshub):
    _c, post, _h = api
    r = post("events", {"events": [_ev(1), _ev(2)]})
    assert r.status_code == 200 and r.get_json() == {"acked_seq": 2}
    assert r.headers["Cache-Control"] == "no-store"
    assert post("events", {"events": [_ev(i) for i in range(501)]}).status_code == 400
    assert post("events", {"events": "x"}).status_code == 400


def test_the_size_caps(api):
    _c, post, _h = api
    big = b'{"events": [], "pad": "' + b"x" * (260 * 1024) + b'"}'
    assert post("events", data=big).status_code == 413
    mid = b'{"methods": [], "pad": "' + b"x" * (70 * 1024) + b'"}'
    assert post("inventory", data=mid).status_code == 413
    assert post("events", data=b"not json").status_code == 400
    assert post("events", data=b"[1, 2]").status_code == 400


def test_inventory(api, cshub):
    _c, post, _h = api
    r = post("inventory", {"methods": [METHOD, "bad name.M"]})
    assert r.get_json() == {"count": 1}
    assert cs_store.inventory.names("gc2", db=cshub.db) == {METHOD}


def test_the_long_poll(api, cshub):
    client, post, h = api
    r = client.get(P + "control?wait=1", headers=h)
    assert r.status_code == 204 and r.data == b""
    assert client.get(P + "control?wait=abc", headers=h).status_code == 400
    req = cs_control.issue("gc2", "load-method", {"method": METHOD}, by="Ryan", db=cshub.db)
    r = client.get(P + "control?wait=99", headers=h)            # clamped to 25; returns at once
    assert r.status_code == 200 and r.get_json()["request"]["id"] == req["id"]
    assert r.get_json()["request"]["args"] == {"method": METHOD}
    assert post(f"control/{req['id']}", {"state": "accepted"}).get_json() == {"ok": True}
    assert post(f"control/{req['id']}", {"state": "bogus"}).status_code == 400


def test_next_and_run_reports(api, cshub):
    _c, post, _h = api
    cshub.ready()
    seq_id, (blank, _s) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1},
                                                   {"name": "26-1183", "kind": "sample", "vial": 3}])
    r = post(f"sequences/{seq_id}/next", {"restarted": False, "status": OK_BLOCK})
    body = r.get_json()
    assert r.status_code == 200 and body["decision"] == "go" and body["run"]["id"] == blank
    df = body["run"]["data_file"]
    r = post(f"runs/{blank}", {"state": "started", "at": "2026-12-01T10:00:00", "data_file": df})
    assert r.get_json() == {"ok": True, "run_state": "starting"}
    assert post(f"runs/{blank}", {"state": "started", "data_file": df + "_9"}).status_code == 409
    assert post(f"sequences/{seq_id}/next", {"restarted": "yes"}).status_code == 400
    assert post(f"sequences/{seq_id}/next", {"status": "ok"}).status_code == 400
    assert post("sequences/999999/next", {}).status_code == 404
    assert post("runs/abc", {}).status_code == 404
```

- [ ] **Step 2: Run them to see them fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_agent_routes_auth.py tests/chemstation/test_chemstation_api.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'chemstation_api'`.

- [ ] **Step 3: Write `chemstation_api.py`**

```python
"""chemstation_api.py: the agent's ChemStation routes (v9; contract §5, §7).

Every route is under ``/api/agent/chemstation/``: ``web_auth.route_class``
treats that prefix as open (no session) and each handler checks the agent's
bearer token itself (``ingest_api._authenticate``; a disabled instrument gets
403). The instrument is always the token's, so another GC's sequence, run or
request is 404. JSON object bodies of at most 64 KiB (``/events`` 256 KiB);
errors are ``{"error": ...}``; every answer is ``Cache-Control: no-store``."""
from __future__ import annotations

import json
import logging
from typing import Any

from flask import Blueprint, Response, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

import admin_auth
import cs_control
import cs_status
import ingest_api
import sequences
from cs_status import BadRequest

log = logging.getLogger("chemstation_api")
bp = Blueprint("chemstation_api", __name__)

MAX_BODY = 64 * 1024
MAX_EVENTS_BODY = 256 * 1024
WAIT_MAX = 25


def _answer(body: Any, status: int = 200):
    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


def _err(message: str, status: int):
    return _answer({"error": message}, status)


def _auth():
    return ingest_api._authenticate(enabled_only=True)


def _body(limit: int):
    """``(dict, None)`` or ``(None, error response)``."""
    if request.content_length is not None and request.content_length > limit:
        return None, _err("the request body is too large", 413)
    try:
        request.max_content_length = limit
    except Exception:  # noqa: BLE001 - older Flask: the checks below still hold
        pass
    try:
        raw = request.get_data(cache=False)
    except RequestEntityTooLarge:
        return None, _err("the request body is too large", 413)
    if len(raw) > limit:
        return None, _err("the request body is too large", 413)
    try:
        body = json.loads(raw or b"null")
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None, _err("the body must be JSON", 400)
    if not isinstance(body, dict) or admin_auth.json_too_deep(body):
        return None, _err("the body must be a JSON object", 400)
    return body, None


@bp.route("/api/agent/chemstation/events", methods=["POST"])
def api_cs_events():
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_EVENTS_BODY)
    if err:
        return err
    try:
        return _answer({"acked_seq": cs_status.add_events(inst["id"], body.get("events"))})
    except BadRequest as exc:
        return _err(str(exc), 400)


@bp.route("/api/agent/chemstation/inventory", methods=["POST"])
def api_cs_inventory():
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    try:
        return _answer({"count": cs_status.set_inventory(inst["id"], body.get("methods"))})
    except BadRequest as exc:
        return _err(str(exc), 400)


@bp.route("/api/agent/chemstation/control", methods=["GET"])
def api_cs_control_wait():
    inst, err = _auth()
    if err:
        return err
    raw = request.args.get("wait", str(WAIT_MAX))
    if not raw.isdigit() or len(raw) > 4:
        return _err("wait must be a whole number of seconds (1-25)", 400)
    req = cs_control.wait_for(inst["id"], wait_s=max(1, min(int(raw), WAIT_MAX)))
    if req is None:
        return Response(status=204, headers={"Cache-Control": "no-store"})
    return _answer({"request": req})


@bp.route("/api/agent/chemstation/control/<request_id>", methods=["POST"])
def api_cs_control_report(request_id):
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    code, out = cs_control.report(inst["id"], request_id, body)
    return _answer(out, code)


@bp.route("/api/agent/chemstation/sequences/<int:seq_id>/next", methods=["POST"])
def api_cs_next(seq_id):
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    restarted, status = body.get("restarted", False), body.get("status")
    if not isinstance(restarted, bool):
        return _err("restarted must be true or false", 400)
    if status is not None and not isinstance(status, dict):
        return _err("status must be an object or null", 400)
    code, out = sequences.next_for_agent(inst["id"], seq_id, restarted=restarted, status=status)
    return _answer(out, code)


@bp.route("/api/agent/chemstation/runs/<int:run_id>", methods=["POST"])
def api_cs_run_report(run_id):
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    code, out = sequences.report_run(inst["id"], run_id, body)
    return _answer(out, code)
```

- [ ] **Step 4: Run them to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_agent_routes_auth.py tests/chemstation/test_chemstation_api.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add chemstation_api.py tests/chemstation/test_agent_routes_auth.py tests/chemstation/test_chemstation_api.py
git commit -m "v9 H: the agent's ChemStation Blueprint (token-checked, size-capped)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H24: `sequences_api`: the pages and the session reads

**Files:**
- Create: `sequences_api.py`
- Test: `tests/chemstation/test_sequences_api_reads.py`

- [ ] **Step 1: Write the failing test**

```python
"""Master §7 session routes (bare Flask; the session gate is app.py's and is
proven by the route-fate test and the booted test): the two pages render
run.html / run_setup.html with the instrument, and every read answers JSON."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import alerts  # noqa: E402
import sequences_api  # noqa: E402

PAGES = {"run.html": "RUN {{ instrument_id }}|{{ instrument_name }}|{{ page }}|{{ nav }}",
         "run_setup.html": "SETUP {{ instrument_id }}|{{ instrument_name }}|{{ page }}",
         "instrument_missing.html": "MISSING {{ instrument_id }}"}


@pytest.fixture()
def client(cshub, tmp_path):
    tpl = tmp_path / "templates"
    tpl.mkdir()
    for name, text in PAGES.items():
        (tpl / name).write_text(text, encoding="utf-8")
    app = flask.Flask(__name__, template_folder=str(tpl))
    app.register_blueprint(sequences_api.bp)
    rendered = []

    def record(sender, template, context, **k):
        rendered.append((template.name, context))
    flask.template_rendered.connect(record, app, weak=False)   # a weak ref would be dropped
    c = app.test_client()
    c.rendered = rendered
    return c


def test_the_run_page(client):
    r = client.get("/instruments/gc2/run")
    assert r.status_code == 200 and r.get_data(as_text=True) == "RUN gc2|GC-2|run|instruments"
    name, ctx = client.rendered[-1]
    assert name == "run.html" and ctx["instrument_id"] == "gc2" and ctx["app_version"]


def test_the_run_setup_page(client):
    r = client.get("/instruments/gc2/run-setup")
    assert r.status_code == 200 and r.get_data(as_text=True) == "SETUP gc2|GC-2|run-setup"


def test_an_unknown_instrument_page_is_404(client):
    r = client.get("/instruments/nope/run")
    assert r.status_code == 404 and r.get_data(as_text=True) == "MISSING nope"


def test_the_reads(client, cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    st = client.get("/api/instruments/gc2/chemstation").get_json()
    assert st["block"]["bridge"] == "ok" and st["live"] is True
    assert client.get("/api/instruments/gc2/chemstation/timeline").get_json()["events"]
    assert client.get("/api/instruments/gc2/chemstation/requests").get_json() == {"requests": []}
    seqs = client.get("/api/instruments/gc2/sequences?state=running,paused").get_json()
    assert [s["id"] for s in seqs["sequences"]] == [seq_id] and seqs["active_id"] == seq_id
    v = client.get(f"/api/sequences/{seq_id}")
    assert v.status_code == 200 and v.headers["Cache-Control"] == "no-store"
    assert v.get_json()["gate"]["decision"] == "go"
    assert client.get("/api/instruments/gc2/qc").get_json()["instrument_id"] == "gc2"
    assert client.get("/api/instruments/gc2/run-setup").get_json()["total"] == 10


@pytest.mark.parametrize("path", ["/api/instruments/nope/chemstation", "/api/instruments/nope/qc",
                                  "/api/instruments/nope/run-setup", "/api/sequences/999999",
                                  "/api/instruments/nope/sequences"])
def test_unknown_ids_are_404(client, path):
    r = client.get(path)
    assert r.status_code == 404 and r.get_json()["error"]


@pytest.mark.parametrize("path", ["/api/instruments/gc2/sequences?state=bogus",
                                  "/api/instruments/gc2/chemstation/timeline?limit=x",
                                  "/api/labvision/samples?date=12/01/2026",
                                  "/api/labvision/samples"])
def test_bad_arguments_are_400(client, path):
    assert client.get(path).status_code == 400


def test_labvision_answers_even_when_down(client):
    body = client.get("/api/labvision/samples?date=2026-12-01").get_json()
    assert body["source"] == "unavailable" and body["error"]          # conftest's closed port


def test_check_is_session_json_without_side_effects(client, cshub):
    r = client.post("/api/sequences/check", json={"instrument_id": "gc2", "method": None,
                                                  "runs": [{"name": "Blank", "kind": "blank"}]})
    assert r.status_code == 200 and "ok" in r.get_json()
    assert client.post("/api/sequences/check", data="x").status_code == 415
    assert client.post("/api/sequences/check", json={"instrument_id": "nope", "runs": []}).status_code == 404
    assert client.post("/api/sequences/check", json={"instrument_id": "gc2", "runs": "x"}).status_code == 400


def test_alert_settings_never_show_the_token(client, cshub):
    alerts.save_settings({"topic": "labtopic123", "token": "tk_secret_1"}, by="t", db=cshub.db)
    body = client.get("/api/alerts/settings").get_json()
    assert body["topic"] == "labtopic123" and body["has_token"] is True
    assert "tk_secret_1" not in str(body)
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_api_reads.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'sequences_api'`.

- [ ] **Step 3: Write `sequences_api.py`** (the admin routes are added in H25)

```python
"""sequences_api.py: the run pages, the hub's ChemStation reads and the admin
routes (v9; contract §7). Every path here is ``session`` in
``web_auth.route_class``; admin routes also need the admin password in a JSON
body (``ingest_api._admin_body``: JSON, 64 KiB) and record
``web_auth.actor()`` as ``by``. Refusals: ``Refused`` → 409 ``{error,
reason}``, ``NotFound`` → 404, ``BadRequest``/``CsSettingsError`` → 400.
Nothing here waits on the GC; pages follow changes through ``/api/live``."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from flask import Blueprint, jsonify, render_template, request

import admin_auth
import alerts
import cs_control
import cs_settings
import cs_status
import cs_store
import ingest_api
import labvision
import qc_check
import run_setup
import sequences
import version
import web_auth
from cs_status import BadRequest, NotFound, Refused

log = logging.getLogger("sequences_api")
bp = Blueprint("sequences_api", __name__)


def _db():
    return admin_auth.hub_db()


def _by() -> str:
    return web_auth.actor()


def _ok(body: Any, status: int = 200):
    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


@bp.errorhandler(Refused)
def _refused(exc):
    return _ok({"error": exc.message, "reason": exc.reason}, 409)


@bp.errorhandler(NotFound)
def _not_found(exc):
    return _ok({"error": str(exc) or "not found"}, 404)


@bp.errorhandler(BadRequest)
def _bad(exc):
    return _ok({"error": str(exc)}, 400)


@bp.errorhandler(cs_settings.CsSettingsError)
def _bad_setting(exc):
    return _ok({"error": getattr(exc, "message", None) or str(exc),
                "field": getattr(exc, "field", None)}, 400)


@bp.errorhandler(admin_auth.NoStore)
def _no_store(exc):
    return _ok({"error": str(exc)}, 503)


def _instrument(iid: str) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=_db())
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return inst


def _limit(default: int, cap: int) -> int:
    raw = request.args.get("limit")
    if raw is None or raw == "":
        return default
    if not raw.isdigit() or len(raw) > 6:
        raise BadRequest(f"limit must be a whole number from 1 to {cap}")
    return max(1, min(int(raw), cap))


def _json_body():
    """A session route's JSON object body (64 KiB)."""
    admin_auth.limit_json_body()
    if not request.is_json:
        return None, _ok({"error": "Expected Content-Type: application/json"}, 415)
    body = admin_auth.get_json_object()
    if not isinstance(body, dict):
        return None, _ok({"error": "Expected a JSON object"}, 400)
    return body, None


# ── pages ───────────────────────────────────────────────────────────────────

def _page(template: str, iid: str, page: str):
    inst = cs_store.cs_instrument.get(iid, db=_db())
    if inst is None:
        return render_template("instrument_missing.html", app_version=version.APP_VERSION,
                               nav="instruments", instrument_id=iid), 404
    return render_template(template, app_version=version.APP_VERSION, nav="instruments",
                           instrument_id=iid, instrument_name=inst.get("name") or iid, page=page)


@bp.route("/instruments/<iid>/run", methods=["GET"])
def run_page(iid):
    return _page("run.html", iid, "run")


@bp.route("/instruments/<iid>/run-setup", methods=["GET"])
def run_setup_page(iid):
    return _page("run_setup.html", iid, "run-setup")


# ── reads (session) ─────────────────────────────────────────────────────────

@bp.route("/api/instruments/<iid>/chemstation", methods=["GET"])
def api_cs_status(iid):
    _instrument(iid)
    return _ok(cs_status.status(iid, db=_db()))


@bp.route("/api/instruments/<iid>/chemstation/timeline", methods=["GET"])
def api_cs_timeline(iid):
    _instrument(iid)
    raw = request.args.get("since")
    since = cs_status.local_text(raw) if raw else None
    if raw and since is None:
        raise BadRequest("since must be a local time YYYY-MM-DDTHH:MM:SS")
    return _ok({"events": cs_store.timeline.list_for(iid, since=since, limit=_limit(500, 500),
                                                     db=_db())})


@bp.route("/api/instruments/<iid>/chemstation/requests", methods=["GET"])
def api_cs_requests(iid):
    _instrument(iid)
    return _ok({"requests": cs_store.requests.list_for(iid, limit=_limit(50, 200), db=_db())})


@bp.route("/api/instruments/<iid>/sequences", methods=["GET"])
def api_sequences(iid):
    _instrument(iid)
    raw = request.args.get("state")
    states = tuple(s for s in raw.split(",") if s) if raw else None
    if states and any(s not in cs_store.SEQ_STATES for s in states):
        raise BadRequest(f"state must be among {', '.join(cs_store.SEQ_STATES)}")
    db = _db()
    draft = cs_store.sequences.draft_for(iid, db=db)
    active = cs_store.sequences.active_for(iid, db=db)
    return _ok({"sequences": cs_store.sequences.list_for(iid, states=states,
                                                         limit=_limit(20, 200), db=db),
                "draft_id": draft["id"] if draft else None,
                "active_id": active["id"] if active else None})


@bp.route("/api/sequences/<int:seq_id>", methods=["GET"])
def api_sequence(seq_id):
    return _ok(sequences.view(seq_id, db=_db()))


@bp.route("/api/instruments/<iid>/qc", methods=["GET"])
def api_qc(iid):
    return _ok(qc_check.view(iid, db=_db()))


@bp.route("/api/instruments/<iid>/run-setup", methods=["GET"])
def api_run_setup(iid):
    _instrument(iid)
    return _ok(run_setup.checklist(iid, db=_db()))


@bp.route("/api/labvision/samples", methods=["GET"])
def api_labvision_samples():
    raw = request.args.get("date") or ""
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise BadRequest("date must be YYYY-MM-DD") from None
    return _ok(labvision.samples_for_date(day, db=_db()))


@bp.route("/api/sequences/check", methods=["POST"])
def api_sequences_check():
    body, err = _json_body()
    if err:
        return err
    iid = body.get("instrument_id")
    if not isinstance(iid, str) or not iid:
        raise BadRequest("instrument_id is required")
    return _ok(sequences.check(iid, runs=body.get("runs"), method=body.get("method"), db=_db()))


@bp.route("/api/alerts/settings", methods=["GET"])
def api_alerts_settings():
    return _ok(alerts.settings(db=_db()))
```

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_api_reads.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences_api.py tests/chemstation/test_sequences_api_reads.py
git commit -m "v9 H: run pages and the session reads (status, timeline, requests, sequences, QC, run setup, LabVision, check)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H25: `sequences_api`: the admin routes

**Files:**
- Modify: `sequences_api.py`
- Test: `tests/chemstation/test_sequences_api_admin.py`

- [ ] **Step 1: Write the failing test**

```python
"""Master §7 admin routes (bare Flask): the admin password in the JSON body,
409 {error, reason} for a refusal, 400 for a bad argument, 404 for an unknown
id, 200 with the changed object."""
from __future__ import annotations

import pytest

from lane_h_helpers import METHOD, cshub, make_sequence, set_admin_password  # noqa: F401

flask = pytest.importorskip("flask")

import alerts  # noqa: E402
import cs_store  # noqa: E402
import qc_check  # noqa: E402
import sequences_api  # noqa: E402

ADMIN = ["/api/admin/instruments/gc2/chemstation/settings", "/api/admin/instruments/gc2/run-setup/tick",
         "/api/admin/instruments/gc2/run-setup/trial", "/api/admin/instruments/gc2/draft",
         "/api/admin/instruments/gc2/draft/discard", "/api/admin/instruments/gc2/draft/start",
         "/api/admin/instruments/gc2/chemstation/abort", "/api/admin/instruments/gc2/qc-only/start",
         "/api/admin/instruments/gc2/qc-only/end", "/api/admin/instruments/gc2/qc-only/run-calibration",
         "/api/admin/instruments/gc2/qc-only/run-qc", "/api/admin/instruments/gc2/qc-only/requeue",
         "/api/admin/sequences/1/pause", "/api/admin/sequences/1/resume",
         "/api/admin/sequences/1/cancel", "/api/admin/sequences/1/runs",
         "/api/admin/sequences/1/runs/1/resolve", "/api/admin/alerts/settings",
         "/api/admin/alerts/test"]


@pytest.fixture()
def admin(cshub, monkeypatch):
    pw = set_admin_password(cshub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    client = app.test_client()

    def post(path, **body):
        r = client.post(path, json=dict(body, password=pw))
        return r.status_code, r.get_json()
    return post, client


@pytest.mark.parametrize("path", ADMIN)
def test_every_admin_route_needs_the_password(admin, path):
    _post, client = admin
    assert client.post(path, json={"password": "wrong"}).status_code == 403
    assert client.post(path, data="x").status_code == 415


def test_settings_tick_and_trial(admin):
    post, _c = admin
    code, body = post("/api/admin/instruments/gc2/chemstation/settings",
                      settings={"bridge_enabled": True, "default_method": METHOD})
    assert code == 200 and body["settings"]["bridge_enabled"] is True
    code, body = post("/api/admin/instruments/gc2/chemstation/settings",
                      settings={"cs_inst_name": "Instrument 2"})
    assert code == 200 and body["settings"]["cs_inst_name"] == "Instrument 2"
    assert body["settings"]["default_method"] == METHOD                      # merged, not replaced
    code, body = post("/api/admin/instruments/gc2/chemstation/settings", settings={"tray_size": 0})
    assert code == 400 and body["error"]
    code, body = post("/api/admin/instruments/gc2/chemstation/settings", control_enabled=True)
    assert (code, body["reason"]) == (409, "checklist")
    assert post("/api/admin/instruments/gc2/run-setup/tick", item=7, done=True)[0] == 200
    assert post("/api/admin/instruments/gc2/run-setup/tick", item=5, done=True)[0] == 400
    code, body = post("/api/admin/instruments/gc2/run-setup/trial", confirm="GC-9")
    assert (code, body["reason"]) == (409, "confirm")
    assert post("/api/admin/instruments/nope/chemstation/settings", settings={})[0] == 404


def test_draft_start_and_discard(admin, cshub):
    post, _c = admin
    rows = [{"name": "Blank", "kind": "blank"}, {"name": "26-1183", "kind": "sample"}]
    code, body = post("/api/admin/instruments/gc2/draft", runs=rows, method=METHOD)
    assert code == 200 and body["sequence"]["state"] == "draft"
    code, body = post("/api/admin/instruments/gc2/draft/start")
    assert code == 409 and body["reason"] and body["error"]
    cshub.ready()
    code, body = post("/api/admin/instruments/gc2/draft/start")
    assert code == 200 and body["sequence"]["state"] == "starting"
    assert post("/api/admin/instruments/gc2/draft/discard")[0] == 404
    assert post("/api/admin/instruments/gc2/draft", runs="x")[0] == 400


def test_abort_needs_the_typed_name(admin, cshub):
    post, _c = admin
    assert post("/api/admin/instruments/gc2/chemstation/abort", confirm="nope")[1]["reason"] == "confirm"
    code, body = post("/api/admin/instruments/gc2/chemstation/abort", confirm="gc-2")
    assert code == 200 and body["request"]["op"] == "abort"


def test_qc_only_routes(admin, cshub):
    post, _c = admin
    cshub.ready()
    assert post("/api/admin/instruments/gc2/qc-only/start", reason="")[0] == 400
    code, body = post("/api/admin/instruments/gc2/qc-only/start", reason="drift")
    assert code == 200 and body["started"] is True and body["qc"]["qc_only"]["reason"] == "drift"
    assert post("/api/admin/instruments/gc2/qc-only/end", resume=True)[1]["reason"] == "no-batch"
    code, body = post("/api/admin/instruments/gc2/qc-only/run-calibration", blank_first=False)
    assert code == 200 and body["runs"][0]["kind"] == "cal"
    assert post("/api/admin/instruments/gc2/qc-only/run-qc", count=0)[0] == 400
    assert post("/api/admin/instruments/gc2/qc-only/run-qc", count=2)[0] == 200
    assert post("/api/admin/instruments/gc2/qc-only/requeue", sample_ids=None)[1]["reason"] == "no-failed-qc"


def test_sequence_routes(admin, cshub):
    post, _c = admin
    cshub.ready()
    seq_id, (r1,) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    base = f"/api/admin/sequences/{seq_id}"
    assert post(base + "/pause")[1]["sequence"]["state"] == "paused"
    assert post(base + "/resume")[1]["sequence"]["state"] == "running"
    code, body = post(base + "/runs", insert={"rows": [{"name": "26-1183", "kind": "sample"}]})
    assert code == 200 and len(body["runs"]) == 2
    assert post(base + f"/runs/{r1}/resolve", action="pass-it")[0] == 400
    assert post(base + f"/runs/{r1}/resolve", action="skip")[1]["reason"] == "action"
    assert post("/api/admin/sequences/999999/pause")[0] == 404
    assert post(base + "/cancel", confirm="x")[1]["reason"] == "confirm"
    assert post(base + "/cancel", confirm="GC-2")[1]["sequence"]["state"] == "cancelled"


def test_alert_routes(admin, monkeypatch):
    post, client = admin

    def no_network(*a, **k):
        raise TimeoutError("no network in tests")
    monkeypatch.setattr(alerts, "post_ntfy", no_network)
    code, body = post("/api/admin/alerts/settings", topic="generate", token="tk_1")
    assert code == 200 and len(body["topic"]) == 24 and "tk_1" not in str(body)
    assert post("/api/admin/alerts/settings", colour=1)[0] == 400
    code, body = post("/api/admin/alerts/test")
    assert code == 200 and body == {"ok": False, "error": "ntfy did not answer within 8 s"}
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_api_admin.py -q`
Expected: FAIL (404 for every admin path: no routes yet).

- [ ] **Step 3: Implement** (append to `sequences_api.py`)

```python
# ── admin (password in the JSON body) ───────────────────────────────────────

def _admin():
    return ingest_api._admin_body()


def _confirm(inst: dict, body: dict) -> None:
    name = inst.get("name") or inst["id"]
    c = body.get("confirm")
    if not isinstance(c, str) or c.strip().casefold() != name.casefold():
        raise Refused("confirm", f"Type the GC's name ({name}) to confirm.")


@bp.route("/api/admin/instruments/<iid>/chemstation/settings", methods=["POST"])
def api_admin_cs_settings(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(run_setup.save_settings(iid, body, by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/run-setup/tick", methods=["POST"])
def api_admin_run_setup_tick(iid):
    body, err = _admin()
    if err:
        return err
    _instrument(iid)
    return _ok(run_setup.tick_item(iid, body.get("item"), done=body.get("done"), by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/run-setup/trial", methods=["POST"])
def api_admin_run_setup_trial(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(run_setup.trial(iid, confirm=body.get("confirm"), end=body.get("end") is True,
                               by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/draft", methods=["POST"])
def api_admin_draft(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.save_draft(iid, runs=body.get("runs"), method=body.get("method"),
                                    by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/draft/discard", methods=["POST"])
def api_admin_draft_discard(iid):
    _body, err = _admin()
    if err:
        return err
    sequences.discard_draft(iid, by=_by(), db=_db())
    return _ok({"ok": True})


@bp.route("/api/admin/instruments/<iid>/draft/start", methods=["POST"])
def api_admin_draft_start(iid):
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.start(iid, by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/chemstation/abort", methods=["POST"])
def api_admin_cs_abort(iid):
    body, err = _admin()
    if err:
        return err
    _confirm(_instrument(iid), body)
    req = cs_control.issue(iid, "abort", {}, by=_by(), db=_db())
    return _ok({"request": cs_control.public(req)})


@bp.route("/api/admin/instruments/<iid>/qc-only/start", methods=["POST"])
def api_admin_qc_only_start(iid):
    body, err = _admin()
    if err:
        return err
    started = qc_check.start_qc_only(iid, by=_by(), reason=body.get("reason"), db=_db())
    return _ok({"started": started, "qc": qc_check.view(iid, db=_db())})


@bp.route("/api/admin/instruments/<iid>/qc-only/end", methods=["POST"])
def api_admin_qc_only_end(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.end_qc_only(iid, by=_by(), resume=body.get("resume"), db=_db()))


@bp.route("/api/admin/instruments/<iid>/qc-only/run-calibration", methods=["POST"])
def api_admin_qc_only_calibration(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.run_calibration(iid, blank_first=body.get("blank_first", True), by=_by(),
                                        db=_db()))


@bp.route("/api/admin/instruments/<iid>/qc-only/run-qc", methods=["POST"])
def api_admin_qc_only_run_qc(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.run_qc(iid, count=body.get("count"), by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/qc-only/requeue", methods=["POST"])
def api_admin_qc_only_requeue(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.requeue(iid, sample_ids=body.get("sample_ids"), by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/pause", methods=["POST"])
def api_admin_sequence_pause(seq_id):
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.pause(seq_id, by=_by(), reason="person", db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/resume", methods=["POST"])
def api_admin_sequence_resume(seq_id):
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.resume(seq_id, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/cancel", methods=["POST"])
def api_admin_sequence_cancel(seq_id):
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.cancel(seq_id, by=_by(), confirm=body.get("confirm"), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/runs", methods=["POST"])
def api_admin_sequence_runs(seq_id):
    body, err = _admin()
    if err:
        return err
    op = {k: v for k, v in body.items() if k != "password"}
    return _ok(sequences.edit_runs(seq_id, op, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/runs/<int:run_id>/resolve", methods=["POST"])
def api_admin_run_resolve(seq_id, run_id):
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.resolve_run(seq_id, run_id, action=body.get("action"), by=_by(), db=_db()))


@bp.route("/api/admin/alerts/settings", methods=["POST"])
def api_admin_alerts_settings():
    body, err = _admin()
    if err:
        return err
    return _ok(alerts.save_settings(body, by=_by(), db=_db()))


@bp.route("/api/admin/alerts/test", methods=["POST"])
def api_admin_alerts_test():
    _body, err = _admin()
    if err:
        return err
    return _ok(alerts.send_test(by=_by(), db=_db()))
```

Note: `alerts.send_test` with no topic raises `Refused("no-topic")` → 409; the test above saves a topic first, so it reaches the (patched) post and answers `{"ok": false, ...}`.

- [ ] **Step 4: Run it to pass (and the reads)**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_sequences_api_admin.py tests/chemstation/test_sequences_api_reads.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sequences_api.py tests/chemstation/test_sequences_api_admin.py
git commit -m "v9 H: admin routes for run setup, drafts, abort, QC only, sequences and alerts

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H26: `cs_ticker`, `cs_status.refresh_live`, and `hub.start` wiring

**Files:**
- Create: `cs_ticker.py`
- Modify: `cs_status.py` (`refresh_live`), `hub.py` (`HubRuntime.__init__`, `HubRuntime.stop`, `start`; new `judge_qc`, `start_chemstation`)
- Test: `tests/chemstation/test_cs_ticker.py`, `tests/chemstation/test_hub_wiring.py`

- [ ] **Step 1: Write the failing tests**

`tests/chemstation/test_cs_ticker.py`:

```python
"""Master §1 cs_ticker: sequences.tick every pass (15 s), rejudge every 60 s,
the 180-day timeline prune once a day (a UTC cutoff), the live summary; one
failing step never stops the others."""
from __future__ import annotations

import time
from datetime import timedelta

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import cs_ticker
import qc_check
import sequences


def _record(monkeypatch, calls, fail=()):
    def step(name):
        def fn(*a, **k):
            calls.append((name, k.get("older_than")))
            if name in fail:
                raise RuntimeError(name)
            return 0
        return fn
    monkeypatch.setattr(sequences, "tick", step("tick"))
    monkeypatch.setattr(qc_check, "rejudge_pending", step("rejudge"))
    monkeypatch.setattr(cs_store.timeline, "prune", step("prune"))
    monkeypatch.setattr(cs_status, "refresh_live", step("live"))


def test_the_schedule(cshub, monkeypatch):
    calls, clock = [], [0.0]
    _record(monkeypatch, calls)
    t = cs_ticker.Ticker(cshub.db, clock=lambda: clock[0])
    now = utcnow()
    t.run_once(now=now)
    assert [c[0] for c in calls] == ["tick", "rejudge", "prune", "live"]
    assert calls[2][1] == cs_status.iso(now - timedelta(days=180))
    calls.clear()
    clock[0] = 30.0
    t.run_once(now=now)
    assert [c[0] for c in calls] == ["tick", "live"]
    calls.clear()
    clock[0] = 61.0
    t.run_once(now=now + timedelta(days=1))
    assert [c[0] for c in calls] == ["tick", "rejudge", "prune", "live"]


def test_a_failing_step_does_not_stop_the_others(cshub, monkeypatch):
    calls = []
    _record(monkeypatch, calls, fail=("tick", "rejudge"))
    cs_ticker.Ticker(cshub.db).run_once(now=utcnow())
    assert [c[0] for c in calls] == ["tick", "rejudge", "prune", "live"]


def test_refresh_live_fills_the_summary(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cs_status.refresh_live(db=cshub.db)
    gc2 = cs_status.live_summary()["gc2"]
    assert gc2["sequence_id"] == seq_id and gc2["gate_reason"] == "go"
    assert gc2["state"] == "STANDBY" and gc2["qc_only"] is False and gc2["eta"] is not None


def test_the_thread(cshub):
    t = cs_ticker.Ticker(cshub.db)
    t.start(interval=0.05)
    assert t.is_alive()
    t.stop(timeout=5)
    time.sleep(0.1)
    assert not t.is_alive()
```

`tests/chemstation/test_hub_wiring.py`:

```python
"""hub.start runs the ChemStation ticker and the alert Sender beside
Maintenance, chains qc_check.on_final into the Worker's on_final hook (a
failing judge never breaks the hook), and HubRuntime.stop stops both."""
from __future__ import annotations

import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent
for _p in (TESTS.parent, TESTS, TESTS / "pipeline", TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from pipeline_helpers import hub as h  # noqa: E402,F401

import hub  # noqa: E402
import qc_check  # noqa: E402


def _start(h, **kw):
    return hub.start(h.conf, data_dir=h.data, notifier=None, conf_fn=lambda: h.conf,
                     maintenance=False, **kw)


def test_the_threads_and_the_qc_hook(h, monkeypatch):
    judged, app_hook = [], []
    monkeypatch.setattr(qc_check, "on_final", lambda sid, db=None, now=None: judged.append(sid))
    rt = _start(h, on_final=app_hook.append)
    try:
        assert rt.cs_ticker.is_alive() and rt.alert_sender.is_alive()
        rt.worker.on_final(123)
        assert judged == [123] and app_hook == [123]
    finally:
        rt.stop(timeout=5)
    assert not rt.cs_ticker.is_alive() and not rt.alert_sender.is_alive()


def test_a_failing_judge_never_breaks_the_hook(h, monkeypatch):
    app_hook = []

    def boom(*a, **k):
        raise RuntimeError("judge failed")
    monkeypatch.setattr(qc_check, "on_final", boom)
    rt = _start(h, on_final=app_hook.append)
    try:
        rt.worker.on_final(7)
        assert app_hook == [7]
    finally:
        rt.stop(timeout=5)


def test_chemstation_off_starts_neither(h):
    rt = _start(h, chemstation=False)
    try:
        assert rt.cs_ticker is None and rt.alert_sender is None
    finally:
        rt.stop(timeout=5)
```

- [ ] **Step 2: Run them to see them fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_ticker.py tests/chemstation/test_hub_wiring.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'cs_ticker'` (and `AttributeError: 'HubRuntime' object has no attribute 'cs_ticker'`).

- [ ] **Step 3: Write `cs_ticker.py`**

```python
"""cs_ticker.py: the hub's one ChemStation housekeeping thread (v9; master §1).

Every pass (15 s): ``sequences.tick`` (request expiry, the 2-minute start
timeout, QC late, agent/ChemStation offline, trial expiry, finishing) and
``cs_status.refresh_live``; every 60 s ``qc_check.rejudge_pending``; once per
local day the 180-day ``cs_timeline`` prune (by ``received_at``, UTC). Each
step is its own try: one failing never stops the others. ``hub.start`` starts
it beside ``Maintenance``; processing pause does not stop it (Contract note 15)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import cs_status
import cs_store
import qc_check
import sequences

log = logging.getLogger("cs_ticker")

TICK_SECONDS = 15.0
REJUDGE_SECONDS = 60.0
TIMELINE_DAYS = 180


class Ticker:
    def __init__(self, db, *, clock: Callable[[], float] = time.monotonic):
        self.db = db
        self.clock = clock
        self._last_rejudge: Optional[float] = None
        self._pruned_day: Optional[str] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _step(self, name: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception:  # noqa: BLE001
            log.exception("cs_ticker: %s failed", name)
            return None

    def run_once(self, now: Optional[datetime] = None) -> dict:
        now = now or datetime.now(timezone.utc)
        out: dict = {"tick": self._step("tick", lambda: sequences.tick(db=self.db, now=now))}
        t = self.clock()
        if self._last_rejudge is None or t - self._last_rejudge >= REJUDGE_SECONDS:
            self._last_rejudge = t
            out["rejudged"] = self._step("rejudge",
                                         lambda: qc_check.rejudge_pending(db=self.db, now=now))
        day = now.astimezone().strftime("%Y-%m-%d")
        if self._pruned_day != day:
            cutoff = cs_status.iso(now - timedelta(days=TIMELINE_DAYS))
            out["pruned"] = self._step("prune", lambda: cs_store.timeline.prune(
                older_than=cutoff, db=self.db))
            if out["pruned"] is not None:
                self._pruned_day = day
        self._step("live", lambda: cs_status.refresh_live(db=self.db, now=now))
        return out

    def start(self, interval: float = TICK_SECONDS) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001 - the loop must survive
                    log.exception("cs_ticker: pass failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="gc-cs-ticker", daemon=True)
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
```

- [ ] **Step 4: `cs_status.refresh_live`** (append to `cs_status.py`)

```python
def refresh_live(*, db=None, now=None) -> None:
    """Rebuild every instrument's live summary from the store (the ticker,
    every 15 s; also right after a hub restart)."""
    import sequences
    db = _db(db)
    now = utc_now(now)
    for row in store.instruments.list(db=db):
        iid = row["id"]
        try:
            block, _seen = cs_store.agent_cs.get(iid, db=db)
            inst = cs_store.cs_instrument.get(iid, db=db)
            seq = cs_store.sequences.active_for(iid, db=db)
            fields = {"qc_only": bool(inst and inst.get("qc_only")),
                      "sequence_id": seq["id"] if seq else None, "gate_reason": None, "eta": None}
            if block:
                fields.update(state=_state_of(block), since=local_text(block.get("acq_status_since")))
            if seq is not None:
                v = sequences.view(seq["id"], db=db, now=now)
                fields.update(gate_reason=(v["gate"] or {}).get("reason"), eta=v["eta"])
            note_live(iid, **fields)
        except Exception:  # noqa: BLE001 - one GC never stops the others
            log.exception("cs_status: live refresh for %s failed", iid)
```

- [ ] **Step 5: Wire `hub.py`**

In `HubRuntime.__init__`, after `self._pause_lock = threading.Lock()` add:

```python
        self.cs_ticker = None          # v9: cs_ticker.Ticker (start_chemstation)
        self.alert_sender = None       # v9: alerts.Sender
```

In `HubRuntime.stop`, replace:

```python
    def stop(self, timeout: float = 10.0) -> None:
        global _running
        if self.maintenance is not None:
```

with:

```python
    def stop(self, timeout: float = 10.0) -> None:
        global _running
        for name in ("cs_ticker", "alert_sender"):
            part = getattr(self, name, None)
            if part is not None:
                try:
                    part.stop(timeout)
                except Exception:  # noqa: BLE001
                    log.exception("hub: stopping %s failed", name)
        if self.maintenance is not None:
```

In `start`, change the signature line `          paused: Optional[bool] = None,` to:

```python
          paused: Optional[bool] = None,
          chemstation: bool = True,
```

replace `final_hook`:

```python
        def final_hook(sample_id: int) -> None:
            exporter.wake()
            if on_final is not None:
                on_final(sample_id)
```

with:

```python
        def final_hook(sample_id: int) -> None:
            exporter.wake()
            judge_qc(sample_id, db)
            if on_final is not None:
                on_final(sample_id)
```

and replace:

```python
    log.info("hub: started (data %s)%s", data,
```

with:

```python
    if chemstation:
        rt.cs_ticker, rt.alert_sender = start_chemstation(db, notifier)
    log.info("hub: started (data %s)%s", data,
```

Add these functions just above `def running()`:

```python
def judge_qc(sample_id: int, db) -> None:
    """v9: judge a QC as soon as its result is final (``qc_check.on_final``);
    never undoes or blocks the result (spec §9)."""
    try:
        import qc_check
        qc_check.on_final(sample_id, db=db)
    except Exception:  # noqa: BLE001
        log.exception("hub: judging sample %s as a QC failed", sample_id)


def start_chemstation(db, notifier: Optional[Notifier]) -> tuple:
    """v9: the ChemStation ticker and the alert Sender, beside Maintenance.
    Not paused with processing (Contract note 15); a failure never stops the hub."""
    ticker = sender = None
    try:
        import cs_ticker
        ticker = cs_ticker.Ticker(db)
        ticker.start()
    except Exception:  # noqa: BLE001
        log.exception("hub: the ChemStation ticker did not start")
    try:
        import alerts
        sender = alerts.Sender(db, notifier=notifier)
        sender.start()
    except Exception:  # noqa: BLE001
        log.exception("hub: the alert sender did not start")
    return ticker, sender
```

- [ ] **Step 6: Run them to pass, plus the existing hub tests**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_ticker.py tests/chemstation/test_hub_wiring.py tests/test_hub_start.py tests/test_hub_pause.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add cs_ticker.py cs_status.py hub.py tests/chemstation/test_cs_ticker.py tests/chemstation/test_hub_wiring.py
git commit -m "v9 H: the ChemStation ticker and alert Sender started by hub.start; QC judged on final

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H27: Live (`sequence`, `qc`, `chemstation`), the agent prefix, and `app.py` registration

**Files:**
- Modify: `live.py` (`KINDS`, `_normalise`, `Bus.since`, `poll`), `web_auth.py` (`AGENT_CS_PREFIX`, `route_class`), `app.py` (register the Blueprints, `_NON_ACTIVITY_PREFIXES`, `_track_activity`, `api_live`)
- Test: `tests/chemstation/test_live_chemstation.py`

- [ ] **Step 1: Write the failing test**

```python
"""Master §6 Live and §7: sequence/qc events name their instrument, /api/live
carries chemstation (memory only), the agent prefix is open, and app.py
registers lane H's Blueprints (checked by source: never import app)."""
from __future__ import annotations

from pathlib import Path

import pytest

import live

ROOT = Path(__file__).resolve().parent.parent.parent


def test_sequence_and_qc_events_name_the_instrument():
    b = live.Bus(boot_id="b")
    c = b.cursor()
    b.publish("sequence", {"instrument_id": "gc2"})
    b.publish("qc", {"instrument_id": "gc1"})
    out = b.since(c)
    assert out["instruments"] == ["gc1", "gc2"] and set(out["kinds"]) == {"sequence", "qc"}


def test_poll_carries_chemstation():
    out = live.poll(None, bus=live.Bus(), chemstation=lambda: {"gc2": {"state": "RUN"}})
    assert out["chemstation"] == {"gc2": {"state": "RUN"}}
    assert live.poll(None, bus=live.Bus(), chemstation=lambda: 1 / 0)["chemstation"] == {}
    assert live.poll(None, bus=live.Bus())["chemstation"] == {}


def test_the_agent_prefix_is_open():
    pytest.importorskip("flask")
    import web_auth
    for path in ("/api/agent/chemstation/events", "/api/agent/chemstation/sequences/12/next",
                 "/api/agent/chemstation/control/<request_id>"):
        assert web_auth.route_class(path) == "open"
    for path in ("/api/agent/chemstationx", "/api/agent/chemstation",
                 "/api/instruments/gc2/chemstation", "/api/admin/sequences/1/pause"):
        assert web_auth.route_class(path) == "session"


def test_app_wires_lane_h():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "app.register_blueprint(chemstation_api.bp)" in src
    assert "app.register_blueprint(sequences_api.bp)" in src
    assert "chemstation=cs_status.live_summary" in src
    assert "_NON_ACTIVITY_PREFIXES = (\"/static/\", web_auth.AGENT_CS_PREFIX)" in src
    assert "path.startswith(_NON_ACTIVITY_PREFIXES)" in src
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_live_chemstation.py -q`
Expected: FAIL (`assert [] == ['gc1', 'gc2']`: unknown kinds are dropped).

- [ ] **Step 3: `live.py`**

Replace `KINDS = ("sample", "agent", "instrument", "notification", "hub")` with:

```python
KINDS = ("sample", "agent", "instrument", "notification", "hub",
         "sequence", "qc")                # v9: {"instrument_id"}, like instrument
```

In `_normalise`, replace `    if kind in ("instrument", "agent"):` with `    if kind in ("instrument", "agent", "sequence", "qc"):`.

In `Bus.since`, replace `            insts.update(i if kind == "instrument" else ())` with `            insts.update(i if kind in ("instrument", "sequence", "qc") else ())`.

In `poll`, replace the signature line `         tasks: Optional[Callable[[], list]] = None,` with:

```python
         tasks: Optional[Callable[[], list]] = None,
         chemstation: Optional[Callable[[], dict]] = None,
```

and in its returned dict, after `        "tasks": list(_safe(tasks, [])),` add:

```python
        # v9: per instrument {state, since, sequence_id, gate_reason, eta, qc_only} (memory)
        "chemstation": _chemstation(chemstation),
```

and add this function above `def poll(`:

```python
def _chemstation(fn: Optional[Callable[[], dict]]) -> dict:
    v = _safe(fn, {})
    return v if isinstance(v, dict) else {}
```

- [ ] **Step 4: `web_auth.py`**

After the `OPEN_PATHS = frozenset({...})` block add:

```python
# v9: the agents' ChemStation routes (chemstation_api) are open by prefix and
# check the bearer token themselves, so their path ids need no exact entries.
AGENT_CS_PREFIX = "/api/agent/chemstation/"
```

In `route_class`, replace `    if path in OPEN_PATHS or path.startswith("/static/"):` with `    if path in OPEN_PATHS or path.startswith(("/static/", AGENT_CS_PREFIX)):`.

- [ ] **Step 5: `app.py`**

After the line `import results_pages; app.register_blueprint(results_pages.bp)  # noqa: E402,E702 (v5.0 lane R: /results, /settings, /help)` add:

```python
import chemstation_api; app.register_blueprint(chemstation_api.bp)  # noqa: E402,E702 (v9: the agents' ChemStation routes)
import sequences_api; app.register_blueprint(sequences_api.bp)  # noqa: E402,E702 (v9: run pages, reads, admin)
import cs_status  # noqa: E402  (v9: /api/live's chemstation summary)
```

After the closing `}` of `_NON_ACTIVITY_PATHS` add:

```python
# v9: prefixes that are never activity (the agents' ChemStation routes carry ids)
_NON_ACTIVITY_PREFIXES = ("/static/", web_auth.AGENT_CS_PREFIX)
```

In `_track_activity`, replace:

```python
    if path in _NON_ACTIVITY_PATHS or path.startswith("/static/") or path.endswith("/stream"):
```

with:

```python
    if (path in _NON_ACTIVITY_PATHS or path.startswith(_NON_ACTIVITY_PREFIXES)
            or path.endswith("/stream")):
```

In `api_live`, replace:

```python
                             tasks=_live_tasks))
```

with:

```python
                             tasks=_live_tasks, chemstation=cs_status.live_summary))
```

- [ ] **Step 6: Run it to pass, plus the live and gate tests**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_live_chemstation.py tests/test_live.py tests/test_live_publishers.py tests/test_web_auth.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add live.py web_auth.py app.py tests/chemstation/test_live_chemstation.py
git commit -m "v9 H: live sequence/qc kinds and chemstation summary; agent prefix open; register Blueprints

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H28: Diagnostics redact the ntfy topic and token

**Files:**
- Modify: `diagnostics.py` (`_STRONG_WORDS`, `known_secrets`, new `ALERTS_KV`, `_ntfy_secrets`)
- Test: `tests/chemstation/test_diagnostics_ntfy.py`

- [ ] **Step 1: Write the failing test**

```python
"""Spec §6: the diagnostics bundle redacts the ntfy topic and token
(is_secret_key and the known-value pass)."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub  # noqa: F401

pytest.importorskip("flask")

import alerts  # noqa: E402
import diagnostics  # noqa: E402

TOPIC = "Xq7_topic_9a8b7c6d5e4f3a2b"
TOKEN = "tk_live_abcdef123456"


def test_the_settings_row_is_a_secret_key():
    assert diagnostics.is_secret_key("alerts_ntfy") is True


def test_the_topic_and_token_are_redacted_everywhere(cshub):
    alerts._save(dict(alerts._load(cshub.db), topic=TOPIC, token=TOKEN), cshub.db)
    secrets = diagnostics.known_secrets(cshub.data, cshub.db)
    text = f"POST https://ntfy.sh/{TOPIC} Authorization: Bearer {TOKEN} done"
    red = diagnostics.redact_text(text, secrets)
    assert TOPIC not in red and TOKEN not in red and "done" in red
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_diagnostics_ntfy.py -q`
Expected: FAIL (`assert False is True` for `is_secret_key("alerts_ntfy")`).

- [ ] **Step 3: Implement** (`diagnostics.py`)

In `_STRONG_WORDS`, replace `"privatekey", "clientsecret"}` with `"privatekey", "clientsecret", "ntfy"}` (v9: `settings_kv["alerts_ntfy"]` holds the alert topic and token).

Add after `NOT_SECRET = {...}`:

```python
ALERTS_KV = "alerts_ntfy"          # v9 (alerts.py): its topic and token are secrets


def _ntfy_secrets(value: Any) -> list:
    """The ntfy topic and token in the alerts settings row (whole values, so
    the known-value pass redacts them wherever they appear)."""
    try:
        d = json.loads(value)
    except (TypeError, ValueError):
        return []
    if not isinstance(d, dict):
        return []
    return [str(d[k]) for k in ("topic", "token") if isinstance(d.get(k), str) and d.get(k)]
```

In `known_secrets`, replace:

```python
            for key, value in conn.execute("SELECT key, value FROM settings_kv"):
                if is_secret_key(key) and value:
```

with:

```python
            for key, value in conn.execute("SELECT key, value FROM settings_kv"):
                if key == ALERTS_KV and value:
                    exact.extend(_ntfy_secrets(value))
                if is_secret_key(key) and value:
```

- [ ] **Step 4: Run it to pass, plus the diagnostics suite**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_diagnostics_ntfy.py tests/test_diagnostics.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add diagnostics.py tests/chemstation/test_diagnostics_ntfy.py
git commit -m "v9 H: diagnostics redact the ntfy topic and token

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H29: Route fates for every new route; the open prefix in `test_route_fates.py`

**Files:**
- Modify: `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md` (rows before `<!-- route-fates:end -->`), `tests/test_route_fates.py`

- [ ] **Step 1: Write the failing test change** (`tests/test_route_fates.py`)

After `LOCAL_ROUTES = {...}` add:

```python
# v9: the agents' ChemStation routes are open by prefix (web_auth.AGENT_CS_PREFIX)
# and check the bearer token themselves (tests/chemstation/test_agent_routes_auth.py).
OPEN_PREFIXES = ("/api/agent/chemstation/",)
AGENT_CS_ROUTES = {
    "/api/agent/chemstation/events", "/api/agent/chemstation/inventory",
    "/api/agent/chemstation/control", "/api/agent/chemstation/control/<request_id>",
    "/api/agent/chemstation/sequences/<int:seq_id>/next",
    "/api/agent/chemstation/runs/<int:run_id>"}
```

In `test_every_route_says_who_may_call_it`, replace:

```python
        self.assertEqual({p for p, a in live.items() if a == "open"}, OPEN_ROUTES)
```

with:

```python
        self.assertEqual({p for p, a in live.items()
                          if a == "open" and not p.startswith(OPEN_PREFIXES)}, OPEN_ROUTES)
        for p, a in live.items():
            if p.startswith(OPEN_PREFIXES):
                self.assertEqual(a, "open", p)
```

and add this test method to `RouteFateTests`:

```python
    def test_the_agent_chemstation_prefix(self):
        under = {p for p in registered_routes() if p.startswith(OPEN_PREFIXES)}
        self.assertEqual(under, AGENT_CS_ROUTES)
```

- [ ] **Step 2: Run it to see it fail**

Run: `python -m pytest -p no:cacheprovider tests/test_route_fates.py -q`
Expected: FAIL in `test_registered_routes_equal_the_table` (37 registered routes have no row yet).

- [ ] **Step 3: Add the rows** to the T4 table, just above `<!-- route-fates:end -->`:

```markdown
| `/api/agent/chemstation/events` | POST | new | open | v9 `chemstation_api` (bearer token, open by prefix): `{events: [{seq, at, kind, from, to, method, data_file, detail}]}` ≤ 500, 256 KiB → `{acked_seq}`; stuck/error/no-injection/external-run pause an active sequence and alert; 401/403, 400, 413 |
| `/api/agent/chemstation/inventory` | POST | new | open | v9 `chemstation_api`: `{methods: [names]}` ≤ 500 (valid `X.M` names kept) → `{count}` |
| `/api/agent/chemstation/control` | GET | new | open | v9 `chemstation_api`: long-poll `?wait=1..25` → 200 `{request: {id, op, args, issued_by, issued_at, expires_at}}` (an abort first) or 204 |
| `/api/agent/chemstation/control/<request_id>` | POST | new | open | v9 `chemstation_api`: `{state: accepted\|done\|refused\|failed, detail, error, status_after}` → `{ok}`; 409 `{error, state}` cancelled/expired ("do not run"); 404 another GC's |
| `/api/agent/chemstation/sequences/<int:seq_id>/next` | POST | new | open | v9 `chemstation_api` → `sequences.next_for_agent`: `{restarted, status}` → `{decision: go\|hold\|stop, reason, run, item, lease, lease_expires_at}`; the go and its lease marked in one transaction; 404 another GC's |
| `/api/agent/chemstation/runs/<int:run_id>` | POST | new | open | v9 `chemstation_api` → `sequences.report_run`: `{state, at, data_file, error, status_after, offline}` → `{ok, run_state}`; idempotent; 409 `stale attempt`; a leased waiting run accepted (D17) |
| `/instruments/<iid>/run` | GET | new | session | v9 `sequences_api`: the run page (`run.html`: `instrument_id`, `instrument_name`, `page`); 404 `instrument_missing.html` |
| `/instruments/<iid>/run-setup` | GET | new | session | v9 `sequences_api`: the run setup page (`run_setup.html`); 404 `instrument_missing.html` |
| `/api/instruments/<iid>/chemstation` | GET | new | session | v9 `sequences_api` → `cs_status.status`: `{block, seen, age_s, live, state, since, time_in_state_s}` |
| `/api/instruments/<iid>/chemstation/timeline` | GET | new | session | v9 `sequences_api`: `?since=<local time>&limit=` → `{events}` (`cs_timeline`) |
| `/api/instruments/<iid>/chemstation/requests` | GET | new | session | v9 `sequences_api`: `?limit=` → `{requests}` (`cs_requests`, newest first) |
| `/api/instruments/<iid>/sequences` | GET | new | session | v9 `sequences_api`: `?state=a,b&limit=` → `{sequences, draft_id, active_id}` |
| `/api/sequences/<int:seq_id>` | GET | new | session | v9 `sequences_api` → `sequences.view`: `{sequence, runs (with first verdicts), gate, eta, rack, agent_live, lease}`; read-only |
| `/api/instruments/<iid>/qc` | GET | new | session | v9 `sequences_api` → `qc_check.view`: QC only, verdicts, the failed QC and the samples before it, pairing, limits age, the newest batch, CAL runs |
| `/api/instruments/<iid>/run-setup` | GET | new | session | v9 `sequences_api` → `run_setup.checklist`: `{items, done, total: 10, trial, trial_allowed, control_enabled, settings}` |
| `/api/labvision/samples` | GET | new | session | v9 `sequences_api` → `labvision.samples_for_date`: `?date=YYYY-MM-DD` → `{samples: [{lab_id, tests, already_run}], source, error?}`; read-only from LabVision (8 s, 60 s cache) |
| `/api/sequences/check` | POST | new | session | v9 `sequences_api` → `sequences.check`: `{instrument_id, runs, method}` → `check_runs` + `{method, tray_size, inventory_size}`; no side effects; JSON, 64 KiB |
| `/api/admin/instruments/<iid>/chemstation/settings` | POST | new | session | v9 `sequences_api` (admin password) → `run_setup.save_settings`: `{settings?, control_enabled?}`; the switch on only when items 1–9 are done (409 `checklist`) |
| `/api/admin/instruments/<iid>/run-setup/tick` | POST | new | session | v9 `sequences_api` (admin) → `run_setup.tick_item`: `{item: 7\|9, done}` |
| `/api/admin/instruments/<iid>/run-setup/trial` | POST | new | session | v9 `sequences_api` (admin) → `run_setup.trial`: `{confirm: <GC name>, end?}`; 60 minutes |
| `/api/admin/instruments/<iid>/draft` | POST | new | session | v9 `sequences_api` (admin) → `sequences.save_draft`: `{runs, method}` → the draft's view |
| `/api/admin/instruments/<iid>/draft/discard` | POST | new | session | v9 `sequences_api` (admin) → `sequences.discard_draft`; 404 no draft |
| `/api/admin/instruments/<iid>/draft/start` | POST | new | session | v9 `sequences_api` (admin) → `sequences.start`: draft → starting + a wake request; 409 `{error, reason}` |
| `/api/admin/instruments/<iid>/chemstation/abort` | POST | new | session | v9 `sequences_api` (admin) → `cs_control.issue(abort)`: `{confirm: <GC name>}` → `{request}`; supersedes undelivered requests |
| `/api/admin/instruments/<iid>/qc-only/start` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.start_qc_only`: `{reason}` → `{started, qc}` |
| `/api/admin/instruments/<iid>/qc-only/end` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.end_qc_only`: `{resume}`; 409 unless the newest batch all passed |
| `/api/admin/instruments/<iid>/qc-only/run-calibration` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.run_calibration`: `{blank_first}` |
| `/api/admin/instruments/<iid>/qc-only/run-qc` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.run_qc`: `{count: 1..10}` |
| `/api/admin/instruments/<iid>/qc-only/requeue` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.requeue`: `{sample_ids: [..] \| null}` |
| `/api/admin/sequences/<int:seq_id>/pause` | POST | new | session | v9 `sequences_api` (admin) → `sequences.pause` (before the next vial) |
| `/api/admin/sequences/<int:seq_id>/resume` | POST | new | session | v9 `sequences_api` (admin) → `sequences.resume` + a wake request |
| `/api/admin/sequences/<int:seq_id>/cancel` | POST | new | session | v9 `sequences_api` (admin) → `sequences.cancel`: `{confirm: <GC name>}` |
| `/api/admin/sequences/<int:seq_id>/runs` | POST | new | session | v9 `sequences_api` (admin) → `sequences.edit_runs`: one of `{insert: {rows, after?, front?}}`, `{remove: [ids]}`, `{move: [ids]}`; vials frozen; 409 `leased` |
| `/api/admin/sequences/<int:seq_id>/runs/<int:run_id>/resolve` | POST | new | session | v9 `sequences_api` (admin) → `sequences.resolve_run`: `{action: retry\|skip\|ran\|rerun-qc\|treat-as-failed}`; a QC is never passed by hand |
| `/api/admin/alerts/settings` | POST | new | session | v9 `sequences_api` (admin) → `alerts.save_settings`: `{server?, topic? ("generate"), token?, events?}`; the token is never returned |
| `/api/alerts/settings` | GET | new | session | v9 `sequences_api` → `alerts.settings`: `{server, topic, has_token, events, test_sent_at, subscribe_url}` |
| `/api/admin/alerts/test` | POST | new | session | v9 `sequences_api` (admin) → `alerts.send_test`: one ntfy publish now → `{ok, sent_at?\|error?}`; 409 `no-topic` |
```

Lane U adds its own row (the read route listing a GC's methods and result columns, `session`) in its own task; nothing here pins how many `session` routes exist, and `OPEN_PREFIXES` covers only `/api/agent/chemstation/`, so its route stays session-gated.

- [ ] **Step 4: Run it to pass**

Run: `python -m pytest -p no:cacheprovider tests/test_route_fates.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/plans/2026-09-28-phase2-T4-routes.md tests/test_route_fates.py
git commit -m "v9 H: route fates for the 37 new routes; the agent ChemStation prefix is open

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task H30: One booted hub proves the wiring

**Files:**
- Test: `tests/chemstation/test_hub_wiring_boot.py`

- [ ] **Step 1: Write the test**

```python
"""One booted hub (tests/bootapp.py, the real app.py) proves lane H's wiring:
the heartbeat's chemstation block and answer, the agent prefix open but
token-checked, /next through gate.decide, the session reads, X-GC-Run linking
a CDF to its run, /api/live's chemstation, and labvision_url refused like
lem_url."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

TESTS = Path(__file__).resolve().parent.parent
for _p in (TESTS, TESTS / "ingest", TESTS / "chemstation"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bootapp import booted, get, post, send, setup_admin  # noqa: E402
from ingest_helpers import auth, heartbeat, ingest, prepared  # noqa: E402
from lane_h_helpers import OK_BLOCK  # noqa: E402

import cs_store  # noqa: E402
import store  # noqa: E402

RUN_ROW = {"name": "26-1183", "kind": "sample", "vial": 3, "vial_pinned": 1, "method": None,
           "batch_id": None, "added_in_qc_only": 0, "note": None}


def test_the_real_app_wires_lane_h(tmp_path):
    hub = prepared(tmp_path)
    db = hub.db
    now = store.now_iso()
    seq_id = cs_store.sequences.create("gc2", state="starting", by="test", method="SIMDISTB.M",
                                       at=now, db=db)
    (run_id,) = cs_store.runs.insert(seq_id, [RUN_ROW], at_position=1, db=db)
    cs_store.sequences.update(seq_id, started_at=now, db=db)
    tok = hub.tokens["gc2"]
    with booted(tmp_path) as (port, _proc, data, _home):
        code, body = heartbeat(port, tok, chemstation=OK_BLOCK)
        assert code == 200 and body["cs_sequence"] == {"id": seq_id} and body["cs_config"] is None
        assert cs_store.agent_cs.get("gc2", db=db)[0]["bridge"] == "ok"

        path = f"/api/agent/chemstation/sequences/{seq_id}/next"
        payload = json.dumps({"restarted": False, "status": OK_BLOCK}).encode()
        jh = {"Content-Type": "application/json"}
        assert send(port, path, payload, jh, auth=False)[0] == 401              # open, token-checked
        assert send(port, path, payload, {**jh, **auth(hub.tokens["gc1"])}, auth=False)[0] == 404
        code, body = send(port, path, payload, {**jh, **auth(tok)}, auth=False)
        assert code == 200, body
        assert (body["decision"], body["reason"], body["item"]) == ("hold", "control-off", 1)
        assert body["lease"] == [] and body["run"] is None
        assert cs_store.sequences.get(seq_id, db=db)["state"] == "running"

        code, view = get(port, f"/api/sequences/{seq_id}")
        assert code == 200 and view["gate"]["reason"] == "control-off"
        assert get(port, f"/api/sequences/{seq_id}", auth=False)[0] == 401    # session-gated

        cs_store.runs.update(run_id, state="ended", attempt=1, data_file="GC2_R000001",
                             started_at=now, ended_at=store.now_iso(), db=db)
        cdf = hub.cdf(name="26-1183").read_bytes()
        code, res = ingest(port, tok, cdf, filename="GC2_R000001.CDF",
                           extra={"X-GC-Run": str(run_id)})
        assert code == 201, res
        assert cs_store.runs.get(run_id, db=db)["sample_id"] == res["sample_id"]

        code, live = get(port, "/api/live")
        assert code == 200 and live["chemstation"]["gc2"]["sequence_id"] == seq_id

        pw = setup_admin(port, data)
        code, body = post(port, "/api/settings", {"password": pw,
                                                  "labvision_url": "http://127.0.0.1:1"})
        assert code == 400 and "labvision_url" in body["error"]
```

- [ ] **Step 2: Run it**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_hub_wiring_boot.py -q`
Expected: PASS. A failure here is a wiring seam: read `tmp_path/boot.log`, fix the module the assertion names, and add a unit test for it first.

- [ ] **Step 3: Commit**

```bash
git add tests/chemstation/test_hub_wiring_boot.py
git commit -m "v9 H: booted-hub test of the heartbeat block, /next, reads, X-GC-Run and live

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Lane H done when

Run each command on its own, with nothing piped after it (its exit status is the result):

```bash
set -o pipefail
python -m pytest -p no:cacheprovider tests/chemstation -q
python -m pytest -p no:cacheprovider tests/test_route_fates.py tests/test_live.py tests/test_live_publishers.py tests/test_lem_machines.py tests/instruments_admin/test_lem_route.py tests/test_diagnostics.py tests/test_hub_start.py tests/test_hub_pause.py tests/test_results_settings_pages.py tests/test_settings.py tests/ingest tests/pipeline -q
python -m pytest -p no:cacheprovider tests -q
node tests/js/run.js
```

Expected: all PASS (the whole suite once, at the end). Then `git log --oneline feat/chemstation-bridge..HEAD` shows one `v9 H:` commit per task (H0–H30), and `git status --short` is clean.

## Critic brief

Give a fresh reviewer: this file, master §2–§7 and §8, spec §5, §7–§15 and §18, and the lane H diff (`git diff <merge-base>..HEAD -- '*.py' docs/superpowers/plans/2026-09-28-phase2-T4-routes.md`), but not the builder's summary. Ask it to answer each with a test name or a code line:

1. **Locking:** does every sequence or run change happen inside one `store.write_txn`? Does `next_for_agent` read the facts, decide and mark the go (attempt + 1, `data_file`, lease, `lease_expires_at`) in one transaction? Is anything inside a transaction opening a second connection (`db=None` or a path) or reaching the network (`qc_check.limits` without `fetch=False`)?
2. **Alerts after commit:** is `cs_status.alert` ever called inside a `write_txn`? (`grep -n "cs_status.alert\|alert(" cs_status.py sequences.py qc_check.py`, then read each call's indentation.)
3. **Fail closed:** can any path answer `go` except `gate.decide`'s go or the lost-go re-send (Contract note 23)? Can the re-send ever give two different runs, or a go to two concurrent asks (`test_two_concurrent_asks_never_both_go` passes `status=None`; try it with `OK_BLOCK` and a go older than 15 s)?
4. **The lease (D17):** does any non-go answer leave `leased_at` on a waiting run or `lease_expires_at` set? Can a report for a run that is not in the current lease be accepted? Is `lease_view` ever shown while the agent is live?
5. **QC:** can any resolve action, re-judge or later revision turn a first verdict into a pass without `qc_gate.judge` saying so? Does `no-verdict` ever release the gate? Does the failed-QC transaction include the verdict, QC only, the pause and every review note (`test_a_failure_inside_the_fail_transaction_commits_nothing`)?
6. **Auth:** is every `/api/agent/chemstation/` handler token-checked first, with `enabled_only=True`? Is any id taken from the body rather than the token's instrument? Is every admin route behind `ingest_api._admin_body()`?
7. **Secrets and text:** is the ntfy topic or token ever logged, returned (`alerts.settings`), or put in an error (`alerts._reason`)? Can a Lab ID or customer reach an outbox row (all facts go through `alerts_text.compose`)?
8. **Times:** is every `*_at` written as UTC (`cs_status.iso`) and every injection-time comparison in the space form (`store.local_dt`)? Does the name + time link convert the run's UTC back to hub-local?
9. **Edge cases worth a test:** an agent whose ledger restarted at seq 1 (its events are acked, not stored: is that acceptable?); a run removed while the agent was live and then run offline from its old lease (Contract note 25); `tick` reverting a `starting` sequence when a draft already exists; `run_qc` when LEM never answered (no stored limits).

