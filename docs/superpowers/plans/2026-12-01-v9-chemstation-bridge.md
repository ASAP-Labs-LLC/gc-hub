# v9.0.0 ChemStation bridge, sequences, QC gate and QC only: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship v9.0.0. The hub builds sequences and runs them on each GC one vial at a time through that GC's agent. It judges every QC against LEM's limits, holds the next vial and turns on QC only when a QC fails, alerts phones by ntfy, and shows a 100-vial rack, timeline, ETA and a run setup checklist.

**Architecture:** The hub decides and the agent acts. The hub holds every sequence, run, verdict and hold in SQLite (schema v5). One pure `gate.decide` answers each `POST /api/agent/chemstation/sequences/<id>/next`. The agent keeps no queue. A bridge thread owns the DDE connection to ChemStation and starts a vial only on a well-formed `go`. Every report it makes goes through a durable outbox. Pure logic (gate, QC judge, vial rules, ETA, alert text, checklist) lives in small modules tested without Flask. Routes are thin Blueprints over service modules.

**Tech Stack:** Python 3.12+ (server runs 3.14), Flask Blueprints, SQLite (`store.py` migrations), stdlib-only agent (`ctypes` DDEML on Windows), vanilla JS modules tested by `node tests/js/run.js`, Selenium smoke tests, ntfy over HTTPS.

**Design of record:** `docs/superpowers/specs/2026-12-01-chemstation-bridge-sequences-qc-design.md` (rev 2, approved). Section numbers below (§n) refer to it. When this plan and the spec differ, this plan's **Contracts** win for names and shapes. The spec wins for behaviour.

---

## 0. How to run this plan

- **Worktree:** `~/Projects/gc-hub/.claude/worktrees/chemstation`, branch `feat/chemstation-bridge` (from v8.3.0). Each lane builder works in its own worktree off this branch (`superpowers:using-git-worktrees`) and merges back after its critic passes.
- **Tests:** `python -m pytest -p no:cacheprovider <paths> -q` and `node tests/js/run.js`. Gate every push on pytest's own exit status: `set -o pipefail`, and never `pytest | tail && git push`.
- **TDD, always:** write the failing test, run it and see it fail for the stated reason, write the least code, run it and see it pass, commit. A step that says "Expected: FAIL" must be run.
- **Critic per lane:** when a lane's tasks are done, a fresh agent reviews the lane's diff blind: it gets the code, this plan's contracts and the spec, but not the builder's summary. Fix what it finds (with a test first), then merge. After all lanes, an **integration critic** reviews the seams (§8 below).
- **Commits:** small, one per task, message `v9 <lane>: <what>`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never commit `.superpowers/`.
- **Never** `import app` in a test. Boot it in a subprocess (`tests/bootapp.py`), or register the one Blueprint on a bare `flask.Flask` (as `tests/instruments_admin/test_lem_route.py` does).
- **Read-only to LEM and LabCore.** Tests never reach the real LEM, LabCore, LabVision or ntfy: conftest points `LEM_URL` at a closed port, and every new outbound client takes its URL from a setting that tests point at a local stub.

## 1. Lanes, order and files

| Lane | Plan file | Depends on | What it delivers |
|---|---|---|---|
| **S** Store | `2026-12-01-v9/lane-S-store.md` | — | Schema v5, `cs_store.py`, purge fates, event kinds, frozen v8.3.0 store test |
| **P** Pure logic | `2026-12-01-v9/lane-P-pure.md` | — | `cs_rules.py`, `cs_settings.py`, `sequence_rules.py`, `gate.py`, `qc_gate.py`, `eta.py`, `alerts_text.py`, `run_setup_rules.py`, shared case files |
| **A** Agent | `2026-12-01-v9/lane-A-agent.md` | contracts only | `agent/gc_agent/chemstation/*`, fake ChemStation, core/config/ledger/sender/tray changes, probe, hook macro |
| **J** JS logic | `2026-12-01-v9/lane-J-js.md` | P's case files | `sequence_logic.js`, `run_view.js`, `run_setup_logic.js` with node tests |
| **H** Hub protocol and services | `2026-12-01-v9/lane-H-hub.md` | S, P | `cs_status.py`, `cs_control.py`, `sequences.py`, `qc_check.py`, `alerts.py`, `labvision.py`, `run_setup.py`, `cs_ticker.py`, `chemstation_api.py`, `sequences_api.py`, ingest/heartbeat/route-class/live/hub.start wiring |
| **U** Pages | `2026-12-01-v9/lane-U-pages.md` | H (routes), J | Run page, builder sheet, run setup page, Settings → Alerts, instrument links, calibration preselect, Selenium smoke |
| **V** Version rollback | `2026-12-01-v9/lane-V-rollback.md` | — (two repos) | Spec D18: the shared updater (`coa-reviewer/deploy/updater/updater.py`) writes `releases.json` and honours `rollback-requested`; the hub's `restart_update.py`, admin routes and the Admin · Server **Roll back** button |
| **R** Release | `2026-12-01-v9/lane-R-release.md` | all | End-to-end test (fake agent + fake ChemStation + booted hub), DEPLOY.md (probe, hook macro, rollout), RELEASING notes, CLAUDE.md, version bump, integration critic, tag v9.0.0 |

**Waves:** 1 = S, P, A, J, V in parallel. 2 = H (after S and P merge). 3 = U. 4 = R.

### File map

Hub (repo root), new:

| File | Responsibility |
|---|---|
| `cs_rules.py` | Name, file and vial rules (§4 "Argument rules"); stdlib only; mirrored by `agent/gc_agent/chemstation/rules.py` |
| `cs_settings.py` | `DEFAULTS`, `clean()` for `instruments.cs_settings`; default QC column pairing |
| `cs_store.py` | Every read/write of the schema-v5 tables and columns |
| `sequence_rules.py` | `assign_vials`, `vial_for_insert`, `data_file_name`, `split_paste`, `parse_csv`, `check_runs` (pure) |
| `gate.py` | `GateFacts`, `RunFact`, `Decision`, `decide`, `settled`, `all_settled` (pure) |
| `qc_gate.py` | `parse_qc_specs`, `judge`, `pairing_check`, `samples_before_bounds` (pure) |
| `eta.py` | `cycle_minutes`, `estimate` (pure) |
| `alerts_text.py` | `compose` (pure; no Lab IDs or customers) |
| `run_setup_rules.py` | `items(facts)`, `control_gate(items)` (pure) |
| `cs_status.py` | Heartbeat `chemstation` block, events → timeline, inventory, run ↔ sample link, live summary |
| `cs_control.py` | Control requests: issue, long-poll wait, report, expiry |
| `sequences.py` | Drafts, check, start, `/next`, run reports, pause/resume/cancel, edit runs, resolve, view, tick |
| `qc_check.py` | LEM limits cache, verdict on final, fail transaction, re-judge, QC only (start, end, calibrate, QC batch, requeue), pairing, QC view |
| `alerts.py` | ntfy settings, `enqueue`, `Sender` thread, `send_test` |
| `labvision.py` | LabVision `/api/samples` client (8 s, 60 s cache) |
| `run_setup.py` | Gathers facts, `checklist(iid)`, `control_ok(iid)`, tick and trial actions |
| `cs_ticker.py` | One hub thread: `sequences.tick` every 15 s, `qc_check.rejudge_pending` every 60 s, timeline prune daily |
| `chemstation_api.py` | Blueprint: `/api/agent/chemstation/*` (token) |
| `sequences_api.py` | Blueprint: hub read routes, admin routes, `/instruments/<id>/run`, `/instruments/<id>/run-setup`, `/api/labvision/samples`, alerts settings |
| `templates/run.html`, `templates/run_setup.html` | Pages |
| `static/js/sequence_logic.js`, `run_view.js`, `run_setup_logic.js` | Pure page logic (node-tested) |
| `static/js/run_page.js`, `sequence_builder.js`, `run_setup_page.js`, `alerts_settings.js` | DOM glue |
| `static/css/run.css` | Rack, timeline, run list, builder, checklist |

Hub, modified: `store.py` (v5 step, `REQUIRED_COLUMNS`, `EVENT_KINDS`), `purge.py`, `ingest_api.py` (heartbeat block and answer, `X-GC-Run`), `pipeline.py` (`submit(..., run_id=None)`), `web_auth.py` (agent prefix), `app.py` (`_NON_ACTIVITY_PATHS`, register Blueprints), `hub.py` (start `cs_ticker` and the alerts `Sender`, chain `qc_check.on_final`), `live.py` (kinds `sequence`, `qc`; `chemstation` per instrument), `diagnostics.py` (redact `alerts_ntfy`), `settings.py` (`labvision_url`), `instruments_api.py` (detail/cards gain run links), `templates/instrument_detail.html`, `templates/instruments_home.html`, `templates/settings.html`, `templates/calibration.html` + `static/js/calibration.js` (`&sample=`), `tests/test_route_fates.py` + the T4 route table, `version.py`.

Agent, new: `agent/gc_agent/chemstation/{__init__,rules,transport,dde,probe,poller,ops,outbox,runner,executor,bridge,control}.py`, `agent/gc_agent/chemstation/hooks/asap_hooks.mac`. Modified: `core.py`, `config.py`, `ledger.py`, `sender.py`, `client.py`, `tray.py`, `agent/build_package.py` (include the subpackage and the `.mac`).

Tests, new: `tests/fakes/fake_chemstation.py`, `tests/fixtures/chemstation/*.json`, `tests/chemstation/` (hub), `tests/agent/test_cs_*.py`, `tests/js/*.test.js`, `tests/store/test_store_v5.py`, `tests/store/v8_3_0/{store,paths}.py`.

## 2. Contracts: schema v5 (lane S owns, everyone reads)

`store.MIGRATIONS` gains one step (index 4). Additive only. Exactly these statements, in this order:

```python
    (  # v5 (v9.0, the ChemStation bridge): live status, sequences, QC verdicts, alerts
        "ALTER TABLE agents ADD COLUMN chemstation TEXT",
        "ALTER TABLE agents ADD COLUMN cs_seen TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_settings TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_control_enabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE instruments ADD COLUMN cs_trial_until TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_trial_by TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_since TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_by TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_reason TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_ended_at TEXT",
        """CREATE TABLE cs_checklist(
            instrument_id TEXT NOT NULL,
            item INTEGER NOT NULL,
            done_by TEXT,
            done_at TEXT,
            note TEXT,
            PRIMARY KEY(instrument_id, item))""",
        """CREATE TABLE cs_timeline(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            agent_seq INTEGER NOT NULL,
            at TEXT NOT NULL,
            kind TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT,
            method TEXT,
            data_file TEXT,
            detail TEXT,
            received_at TEXT NOT NULL)""",
        "CREATE UNIQUE INDEX cs_timeline_seq ON cs_timeline(instrument_id, agent_seq)",
        "CREATE INDEX cs_timeline_at ON cs_timeline(instrument_id, at)",
        """CREATE TABLE cs_inventory(
            instrument_id TEXT NOT NULL,
            name TEXT NOT NULL,
            seen_at TEXT NOT NULL,
            PRIMARY KEY(instrument_id, name))""",
        """CREATE TABLE cs_requests(
            id TEXT PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            op TEXT NOT NULL,
            args TEXT,
            state TEXT NOT NULL,
            issued_by TEXT,
            issued_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            delivered_at TEXT,
            accepted_at TEXT,
            finished_at TEXT,
            detail TEXT,
            error TEXT,
            status_after TEXT)""",
        "CREATE INDEX cs_requests_inst ON cs_requests(instrument_id, state, issued_at)",
        """CREATE TABLE sequences(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            state TEXT NOT NULL,
            method TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            started_at TEXT,
            ended_at TEXT,
            paused_at TEXT,
            paused_by TEXT,
            pause_reason TEXT,
            qc_only_carrier INTEGER NOT NULL DEFAULT 0,
            first_ask_at TEXT,
            lease_expires_at TEXT)""",
        "CREATE INDEX sequences_inst ON sequences(instrument_id, state, id)",
        "CREATE UNIQUE INDEX sequences_one_active ON sequences(instrument_id) "
        "WHERE state IN ('starting', 'running', 'paused')",
        "CREATE UNIQUE INDEX sequences_one_draft ON sequences(instrument_id) WHERE state='draft'",
        """CREATE TABLE sequence_runs(
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES sequences(id),
            position INTEGER NOT NULL,
            vial INTEGER,
            vial_pinned INTEGER NOT NULL DEFAULT 0,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            method TEXT,
            attempt INTEGER NOT NULL DEFAULT 0,
            data_file TEXT,
            state TEXT NOT NULL DEFAULT 'waiting',
            state_detail TEXT,
            batch_id TEXT,
            added_in_qc_only INTEGER NOT NULL DEFAULT 0,
            started_at TEXT,
            ended_at TEXT,
            sample_id INTEGER REFERENCES samples(id),
            resolution TEXT,
            resolved_by TEXT,
            note TEXT,
            leased_at TEXT,
            offline INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT)""",
        "CREATE INDEX sequence_runs_seq ON sequence_runs(sequence_id, position)",
        "CREATE UNIQUE INDEX sequence_runs_file ON sequence_runs(data_file) WHERE data_file IS NOT NULL",
        "CREATE INDEX sequence_runs_sample ON sequence_runs(sample_id)",
        """CREATE TABLE qc_verdicts(
            id INTEGER PRIMARY KEY,
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER NOT NULL,
            instrument_id TEXT NOT NULL,
            run_id INTEGER,
            qc_name TEXT NOT NULL,
            injection_dt TEXT,
            at TEXT NOT NULL,
            outcome TEXT NOT NULL,
            reason TEXT,
            cuts TEXT,
            limits TEXT,
            first INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT)""",
        "CREATE UNIQUE INDEX qc_verdicts_rev ON qc_verdicts(sample_id, revision)",
        "CREATE INDEX qc_verdicts_inst ON qc_verdicts(instrument_id, first, injection_dt)",
        """CREATE TABLE alert_outbox(
            id INTEGER PRIMARY KEY,
            at TEXT NOT NULL,
            instrument_id TEXT,
            event TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            priority TEXT NOT NULL,
            click TEXT,
            dedupe_key TEXT,
            state TEXT NOT NULL DEFAULT 'pending',
            tries INTEGER NOT NULL DEFAULT 0,
            next_try_at TEXT NOT NULL,
            sent_at TEXT,
            error TEXT)""",
        "CREATE INDEX alert_outbox_due ON alert_outbox(state, next_try_at)",
        "CREATE UNIQUE INDEX alert_outbox_dedupe ON alert_outbox(dedupe_key) WHERE dedupe_key IS NOT NULL",
    ),
```

- `attempt`: 0 until the run is first sent; each `go` for it increments it. `data_file` is set by the `go` (§3 `sequence_rules.data_file_name`). A retry clears neither: the next `go` makes a new attempt and a new name.
- `first_ask_at`: when the agent's first `/next` for the sequence arrived (`starting` → `running`).
- `leased_at`: when the run was first put in a lease (spec D17); its `data_file` (attempt + 1) is set then and kept while it stays leased and unstarted. `offline`: 1 when the agent reported it run while the hub was unreachable. `sequences.lease_expires_at`: the newest lease's end (issue + 12 h).
- `dedupe_key`: an alert that must be sent at most once (e.g. `qc-late:<run_id>`). `INSERT OR IGNORE`.
- `REQUIRED_COLUMNS` gains every new table and column. `store.SCHEMA_VERSION` becomes 5.
- `store.EVENT_KINDS` gains, in this order: `"cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked", "cs_trial", "sequence_started", "sequence_paused", "sequence_resumed", "sequence_cancelled", "sequence_finished", "sequence_edited", "run_resolved", "qc_verdict", "qc_failed", "qc_only_started", "qc_only_ended"`.
- `purge.OWNER_COLUMNS["qc_verdicts"] = "sample_id"`. New fate: `purge.UNLINK_COLUMNS = {"sequence_runs": "sample_id"}`. In the purge transaction it runs `UPDATE sequence_runs SET sample_id=NULL WHERE sample_id IN <doomed>` before samples are deleted. `KNOWN_REFERENCES` gains `("qc_verdicts", "sample_id", "samples")` and `("sequence_runs", "sample_id", "samples")`.

## 3. Contracts: pure modules (lane P owns)

All pure, with no Flask, DB or clock reads; `now` is passed in. Times are aware `datetime`s in UTC inside, ISO strings at the edges. Injection times (`samples.injection_dt`) are naive hub-local strings `YYYY-MM-DDTHH:MM:SS`; compare them only with each other, never with UTC stamps.

### 3.1 `cs_rules.py` (hub) = `agent/gc_agent/chemstation/rules.py` (agent)

```python
METHOD_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\.M")          # fullmatch
SAMPLE_NAME_RE = re.compile(r"[A-Za-z0-9_.\-](?:[A-Za-z0-9 _.\-]{0,38}[A-Za-z0-9_.\-])?")  # 1–40, no edge spaces, no quotes
DATA_FILE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
DDE_SERVICE_RE = re.compile(r"[A-Za-z0-9 _.-]{1,64}")
INSTRUMENT_NUMBER = range(1, 9)
TRAY_MAX = 150

def valid_method(v) -> bool
def valid_sample_name(v) -> bool
def valid_data_file(v) -> bool
def valid_vial(v, tray_size: int) -> bool        # int (not bool), 1..tray_size
def valid_dde_service(v) -> bool                 # None is valid (= read win.ini)
def valid_instrument_number(v) -> bool
```

Both copies are pinned by `tests/fixtures/chemstation/name_rules.json`: `{"method": [[value, ok], ...], "sample_name": [...], "data_file": [...], "vial": [[value, tray_size, ok], ...], "dde_service": [...], "instrument_number": [...]}`. Hub test `tests/chemstation/test_cs_rules.py` and agent test `tests/agent/test_cs_rules.py` each run every case.

### 3.2 `cs_settings.py`

```python
DEFAULTS = {"bridge_enabled": False, "cs_instrument": 1, "dde_service": None,
            "tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100,
            "cal_name": None, "default_method": None,
            "stuck_minutes": 10, "verdict_minutes": 20, "qc_columns": {}}
RESULT_COLUMNS = tuple(distill.CSV_HEADER[2:28])   # the 26 numeric 2887/D86 columns

class CsSettingsError(ValueError):
    def __init__(self, field: str, message: str): ...

def clean(raw: Mapping | None, *, base: Mapping | None = None) -> dict
    # base (default DEFAULTS) updated with raw's known keys; unknown keys -> CsSettingsError("_", ...)
    # rules: bridge_enabled bool; cs_instrument cs_rules.valid_instrument_number; dde_service valid_dde_service;
    # tray_size int 1..TRAY_MAX; blank/qc/cal vial valid_vial and all three distinct;
    # cal_name None or valid_sample_name; default_method None or valid_method;
    # stuck_minutes int 2..120; verdict_minutes int 5..240;
    # qc_columns {str (1..200 chars): column in RESULT_COLUMNS}, at most 20 entries
def from_row(text: str | None) -> dict              # stored JSON -> clean(); bad/absent -> DEFAULTS copy
def default_qc_column(test_name: str) -> str | None
    # by the name's ending, case-insensitive, after the last comma if any:
    # "IBP"->"2887 IBP", "10% Recovery"->"2887 T10", "50% Recovery"->"2887 T50",
    # "90% Recovery"->"2887 T90", "FBP"->"2887 FBP", "5% Recovery"->"2887 T5",
    # "95% Recovery"->"2887 T95", "<n>% Recovery" (n in 20..80 step 10)->"2887 T<n>"; else None
def qc_columns_for(settings: dict, test_names: Iterable[str]) -> dict[str, str | None]
    # settings["qc_columns"] wins, else default_qc_column
```

### 3.3 `sequence_rules.py` (mirrored by `static/js/sequence_logic.js`)

```python
RUN_KINDS = ("sample", "test", "qc", "blank", "cal")
REUSABLE = {"blank": "blank_vial", "qc": "qc_vial", "cal": "cal_vial"}
MAX_RUNS = 200

def assign_vials(rows: list[dict], settings: dict) -> list[dict]
    # rows: [{"kind": str, "vial": int|None (typed), "name": str}] in run order
    # returns one dict per row: {"vial": int|None, "pinned": bool, "problem": None|"clash"|"over-tray"|"no-vial"}
    # 1 typed vial -> kept, pinned=True ("over-tray" if > tray_size)
    # 2 untyped reusable kind -> its saved vial (settings[REUSABLE[kind]]), pinned=False
    # 3 other untyped rows, in order -> lowest vial >= 1 not typed by any row, not reserved
    #   (blank_vial, qc_vial, cal_vial), not already given; none left -> vial None, "no-vial"
    # 4 clash: two or more rows on one vial, unless every row on it is the same reusable
    #   kind AND the vial is that kind's saved vial; every row on a clashing vial gets "clash"
def vial_for_insert(kind: str, typed: int | None, used: set[int], settings: dict) -> tuple[int | None, str | None]
    # after start (vials frozen): typed -> (typed, problem) where problem "over-tray" or "clash"
    #   (clash when typed in used and not a reusable kind on its saved vial);
    # untyped reusable -> saved vial; else lowest vial not in used and not reserved; none -> (None, "no-vial")
def data_file_name(instrument_id: str, run_id: int, attempt: int) -> str
    # code = instrument_id upper-cased, keep [A-Z0-9], max 8 chars ("gc2" -> "GC2")
    # attempt 1 -> f"{code}_R{run_id:06d}"; attempt n>1 -> f"{code}_R{run_id:06d}_{n}"
    # always cs_rules.valid_data_file
def split_paste(text: str) -> list[str]             # split on \r \n , ; \t; strip; drop empties; keep order
def parse_csv(text: str) -> dict
    # {"rows": [{"name", "vial": int|None, "kind": str|None}], "errors": [str]}
    # header row recognised when a cell (case-insensitive, trimmed) is one of
    # "lab id", "labid", "lab_id", "sample id", "sample"; optional "vial", "kind" columns.
    # No header: first cell of each line. Blank lines skipped. > MAX_RUNS rows -> error. Quotes per RFC 4180.
def check_runs(rows: list[dict], settings: dict, inventory: set[str], method: str | None,
               already_run: dict[str, str]) -> dict
    # {"ok": bool, "errors": [{"row": i|None, "message"}], "notes": [{"row": i, "message"}], "vials": assign_vials(...)}
    # errors: 0 rows; > MAX_RUNS; bad kind; name fails cs_rules.valid_sample_name;
    #   any vial problem; method None or not in inventory (empty inventory -> "the GC PC hasn't sent its method list yet")
    # notes: a sample name twice; a sample name in already_run (value = where/when text)
```

Shared case file `tests/fixtures/chemstation/assign_vials_cases.json`: `[{"name", "settings", "rows", "expect"}]`; `tests/chemstation/test_sequence_rules.py` and `tests/js/sequence_logic.test.js` both run every case.

### 3.4 `gate.py`

```python
@dataclass(frozen=True)
class RunFact:
    id: int
    position: int
    kind: str                  # RUN_KINDS
    state: str                 # waiting|starting|running|ended|failed|refused|unknown|removed|skipped
    vial: int | None
    resolution: str | None     # retry|skip|ran|rerun-qc|treat-as-failed|None
    verdict: str | None        # qc runs: first verdict outcome pass|fail|no-verdict, else None
    ended_at: datetime | None

@dataclass(frozen=True)
class GateFacts:
    seq_state: str
    runs: tuple[RunFact, ...]
    control_ok: bool           # cs_control_enabled AND run_setup items 1,2,3,5,8 pass
    control_item: int | None   # the first failing item (None when only the switch is off)
    trial_open: bool
    blank_vial: int
    qc_only: bool
    latest_first_verdict: str | None   # GC's newest first verdict since QC only last ended
    verdict_minutes: int
    now: datetime

@dataclass(frozen=True)
class Decision:
    decision: str              # go|hold|stop
    reason: str                # stopped|control-off|paused|run-in-progress|needs-a-person|
                               # waiting-qc|no-limits|qc-only|nothing-to-run|go
    run_id: int | None = None  # go: the run to start; needs-a-person/waiting-qc/no-limits: the run
    item: int | None = None    # control-off: the failing checklist item
    late: bool = False         # waiting-qc past verdict_minutes

def settled(r: RunFact) -> bool
    # state in (removed, skipped) or resolution is not None
    # or (state == "ended" and (r.kind != "qc" or r.verdict in ("pass", "fail")))
def all_settled(runs) -> bool
def next_waiting(runs) -> RunFact | None          # state waiting, lowest position
def decide(f: GateFacts) -> Decision               # spec §10 rows 1-9, first match wins
MAX_LEASE = 50
def lease(f: GateFacts, go_run_id: int) -> tuple[int, ...]   # spec D17 / §10 "The lease"
    # the waiting runs after go_run (position order) the gate would pass once earlier ones end
    # normally, stopping AFTER the first qc run; () when go_run is qc, when f.trial_open, and it
    # stops BEFORE a sample when f.qc_only or f.latest_first_verdict == "fail"; at most MAX_LEASE
```

Row details: row 2 lets the trial through only when `next_waiting` is a `blank` with `vial == blank_vial`. Row 5 looks at `failed|refused|unknown` with `resolution is None`. Row 6 looks at `qc` runs with `state == "ended"`, `resolution is None` and `verdict in (None, "no-verdict")`: `None` → `waiting-qc` (late when `now - ended_at > verdict_minutes`), `no-verdict` → `no-limits`. Row 7 applies when the next waiting run is a `sample` and (`qc_only` or `latest_first_verdict == "fail"`). Row 8 holds `nothing-to-run`; the caller finishes the sequence when `all_settled`.

### 3.5 `qc_gate.py`

```python
@dataclass(frozen=True)
class Spec:
    test_name: str; sample: str; expected: float; low: float; high: float; correction: float
    last_qc_value: float | None; last_qc_at: str | None

@dataclass(frozen=True)
class QcSpecs:
    uid: str
    targets: dict[str, tuple[str, ...]]   # casefolded QC sample name -> its test names (LEM order)
    names: dict[str, str]                 # casefolded -> LEM's spelling
    specs: dict[tuple[str, str], Spec]    # (casefolded sample, test_name) -> Spec (valid entries only)
    fetched_at: datetime

def parse_qc_specs(payload, uid: str, fetched_at: datetime) -> QcSpecs | None
    # payload = LEM /api/machines body; the machine whose machine_uid == uid; None if absent.
    # qc_targets: [{"sample", "test"}]; effective_specs: [{test_name, sample_id, expected, low, high,
    #   correction, last_qc_value, last_qc_at, ...}]. Valid spec: test_name and sample_id non-empty str,
    #   expected/low/high/correction finite numbers (not bool), low <= high. Invalid entries dropped.
    # Fixture: tests/fixtures/chemstation/lem_machines_2026-12-01.json (real, trimmed to the two GCs).

@dataclass(frozen=True)
class Verdict:
    outcome: str                # pass|fail|no-verdict
    reason: str                 # plain words, e.g. "90% Recovery read 329.1, limits 331.5-338.3"
    cuts: tuple[dict, ...]      # {test, column, raw, value, low, high, expected, correction, form, ok}

def judge(row: Mapping[str, Any], qc_name: str, specs: QcSpecs | None, columns: Mapping[str, str | None],
          forms: Mapping[str, str], now: datetime, max_age: timedelta = timedelta(hours=24)) -> Verdict
    # no-verdict: specs None; now - fetched_at > max_age; qc_name not in targets; no targets;
    #   any target test without a valid Spec; any target test with no column.
    # Per test: raw = float(row[column]) or None (empty/non-number -> cut fails, "no value");
    #   form = forms.get(test, "corrected"); value = raw + correction if form == "corrected" else raw;
    #   ok = low <= value <= high. Any cut not ok -> fail, else pass.

def pairing_check(specs: QcSpecs, qc_name: str, columns: Mapping[str, str | None],
                  hub_row: Mapping[str, Any] | None, tol: float = 0.005) -> list[dict]
    # hub_row: the hub's result row for LEM's last_qc_at injection (None = not in the hub yet)
    # per target test: {test, column, lem_value, hub_raw, hub_corrected, state: matches|differs|unknown,
    #                   form: raw|corrected|None, matching_column: str|None}
    # matches when |lem - raw| <= tol (form raw) or |lem - (raw + correction)| <= tol (form corrected);
    # differs: name the RESULT_COLUMNS column whose raw or corrected value matches, if any.

def samples_before_bounds(failed_injection: str, last_pass_injection: str | None,
                          last_qc_only_end_local: str | None) -> tuple[str, str]
    # (start, end) naive-local strings: start = max(of the given, failed - 24 h); end = failed_injection.
```

### 3.6 `eta.py`

```python
DEFAULT_CYCLE_MIN = 20.0
FALLBACK_CAP_MIN = 90.0
def cycle_minutes(sequence_gaps_min: list[float], day_gaps_min: list[float]) -> float
    # median of the last 20 sequence_gaps if >= 5 of them; else median of day_gaps capped at 90; else 20
def estimate(now: datetime, *, current_started_at: datetime | None, current_cycle_min: float | None,
             waiting_cycles_min: list[float], hold_reason: str | None, held_since: datetime | None) -> dict
    # {"finish_at": iso|None, "minutes_left": float|None, "on_hold": bool, "hold_reason": str|None,
    #  "was_due_at": iso|None}
    # on hold (paused, qc-only, needs-a-person): finish_at None, was_due_at = the estimate at held_since.
    # current run time left = max(0, cycle - elapsed). waiting-qc is not a hold (the estimate continues).
```

### 3.7 `alerts_text.py`

```python
EVENTS = {  # event: priority (ntfy names)
    "qc-failed": "urgent", "sequence-paused": "urgent", "qc-late": "urgent", "qc-no-limits": "urgent",
    "agent-offline": "urgent", "pc-used": "high", "agent-restarted": "high",
    "sequence-started": "default", "sequence-finished": "default", "qc-only-ended": "default",
    "test": "default"}
ALLOWED_FACTS = ("instrument", "cut", "value", "low", "high", "vial", "minutes", "state",
                 "runs", "finish", "person", "reason_code")
def compose(event: str, facts: Mapping) -> tuple[str, str, str]   # (title, body, priority)
    # only ALLOWED_FACTS are read; every other key is ignored. Text as spec §12's examples.
    # Every value is re-rendered: numbers via format(x, ".1f"); "instrument" and "person" pass
    # cs_rules.valid_sample_name-like check [A-Za-z0-9 _.\-]{1,40} else replaced by "the GC"/"someone";
    # "cut" must be a known cut label ("IBP","5%",...,"95%","FBP") else "a cut".
    # reason_code in ("stuck","error","no-injection","refused","failed","unknown","external-run",
    #   "restarted","agent-offline") picks the body sentence.
```

### 3.8 `run_setup_rules.py`

```python
ITEMS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
CONTROL_ITEMS = (1, 2, 3, 5, 8)      # re-derived every time; any failing -> gate control-off
def items(f: Mapping) -> list[dict]
    # each {"item", "title", "done": bool, "detail": str, "who": str, "blocked_by": int|None, "action": str|None}
    # f keys: bridge_enabled, block (agent chemstation dict|None), block_age_s, inst_name, cs_inst_name,
    #   timeline_starts, timeline_ends, timeline_days, settings_complete, lem_uid, qc_name, targets,
    #   pairing (the list pairing_check returns, or [] when LEM has no answer),
    #   ever_matched ({test_name: bool}, from qc_check.PAIRING_KEY), alerts_ready,
    #   ticks ({item: {done_by, done_at}}), consent (bool|None), trial (dict|None), tries (dict op->last),
    #   control_enabled
    # rules exactly per spec §14 table, except item 2 also needs ChemStation's instrument name to
    #   equal the hub's (casefold, trimmed): the agent refuses every vial while they differ;
    # 5: lem_uid and qc_name and targets and no "differs" and
    #   every target test ever_matched; 7 and 9: ticked; 10: control_enabled and 1-9 done.
def control_gate(item_list: list[dict], control_enabled: bool) -> tuple[bool, int | None]
    # (True, None) when control_enabled and every CONTROL_ITEMS item done; else (False, first failing or None)
def trial_allowed(item_list) -> bool  # items 1-8 done
```

### 3.9 Coordinator rulings after the wave-1 reviews (2026-12-02)

- **`gate.settled`** (safety): a `qc` run is settled only when `removed`/`skipped`, or ended with a first verdict `pass`/`fail`, or resolved `rerun-qc`/`treat-as-failed`. A `qc` run resolved `ran` (or `ended`) without a pass/fail verdict is **not** settled: row 6 holds `waiting-qc` (or `no-limits`). A run state outside the nine known states, or a kind outside `RUN_KINDS`, holds `needs-a-person` and stops a lease.
- **QC only holds every sample** (lane H review): when QC only is on, every `sample` holds `qc-only` (and stops a lease), whatever the nearest QC says; the coverage rule below applies only while QC only is off.
- **QC coverage** (row 7, second review): a `sample` may start only when the **nearest `qc` run before it** (highest position below it, not `removed`) ended with a first verdict `pass` (resolution none or `ran`). Its verdict `fail` or resolution `treat-as-failed` → hold `qc-only`; unjudged (no verdict, `no-verdict`, resolved `rerun-qc`, or `skipped`) → hold `waiting-qc` (late → as row 6). No `qc` run before it → the existing rule (QC only on or the GC's latest first verdict `fail` → `qc-only`). The lease stops before a sample this rule would hold. **A `qc` run can't be skipped:** `sequences.resolve_run` refuses `skip` on a `qc` run (409 `reason: "qc-skip"`, "A QC run can't be skipped: re-run it, or treat it as failed"), and the run page offers no Skip on QC runs. **A lost-go re-send** with a waiting run before the go run gets an empty lease.
- **A QC before every sample** (D9 made strict): `sequence_rules.check_runs` errors when a `sample` run has no `qc` run before it ("Put a QC before the first sample."); `sequences.edit_runs` refuses an insert, remove or move that leaves a waiting sample with no `qc` run before it (Refused `qc-first`), checked on the new list only for samples the edit added or moved, or that lost their QC through it (so an unrelated edit is never blocked by an older state); only blanks and tests may be inserted at the front. The coverage rule counts a QC only when it `ended` (or was `unknown` and resolved `ran`).
- **Attempts** (lane H review): a run's verdict is the verdict of its CURRENT attempt's sample: `retry` clears `sample_id` and `data_file` (a new name on the next go), a CDF links to a run only when its stem (or `.D` folder) matches the run's current `data_file`, and gate facts use only the current attempt's verdict.
- **A removed run's vial is never reused** (lane U review): its tube stays in the tray, so a run inserted after start never gets the vial of any run of the sequence, removed ones included.
- **`gate.lease`** returns `()` unless `seq_state == "running"`, `control_ok`, and every run other than the go run is settled or waiting (the lost-go re-send path computes a lease without `decide`).
- **Reserved vials:** a row typed onto `blank_vial`/`qc_vial`/`cal_vial` whose kind is not that vial's kind gets problem **`reserved`** (in `assign_vials`, `vial_for_insert`, and the JS mirrors; precedence `over-tray` > `reserved` > `clash`). So a customer sample can never sit in the QC vial.
- **CSV** (`parse_csv`, `split_paste`, and the JS mirrors) are pinned by `tests/fixtures/chemstation/csv_cases.json` (`{"parse_csv": [{name, input, expect}], "split_paste": [...]}`), run by both pytest and node: Python's `csv.reader` (excel dialect) splits records and the JS mirrors it; only spaces and tabs are trimmed; a leading BOM is dropped; errors are `Row <record number>: …` (header and blank records counted); one error per row (vial checked before kind); vial text `[0-9]{1,4}`; more than 200 data rows → only the cap error; a cell over 1000 characters or a text over 1,000,000 characters refuses the file.
- **`qc_gate.judge`**: limits fetched in the future count as unusable (no verdict). **`alerts_text`** clamps numbers (no overflow, no 300-digit bodies); `offline-runs` (D17) is part of `EVENTS`. Names in `instrument`/`person` come from the hub's own records (instrument display name, signed-in user), not from samples.
- **`cs_store`**: a `None` stamp is refused (never silently skipped by `INSERT OR IGNORE`); every `*_at` written through `update(...)` is normalised to the §4 UTC form; `inventory.replace` refuses a bare string; `runs.insert` refuses a kind outside `RUN_KINDS`.

## 4. Contracts: hub data access (lane S owns `cs_store.py`)

**Times (coordinator ruling):** every `*_at` column is UTC ISO (`store.now_iso()` form), except `samples.injection_dt` and `qc_verdicts.injection_dt` (naive hub-local, stored with a space). A run's `started_at`/`ended_at` come from the agent's report `at` (naive GC-PC local, the same clock as the CDF's injection time), read as hub-local and converted to UTC on receipt, so a run reported late (D17) keeps its real time. Comparing a run with an injection time converts the run's UTC back to hub-local naive. The hub and the GC PCs share the lab's time zone.

Namespaces as in `store.py` (classes with static methods). Every function takes `db` as `store.Db` (a path, a connection, or None for the hub's), and writes go through `store._writing(db)` so a caller inside `store.write_txn(conn)` passes `conn` and commits together. Rows come back as plain dicts with JSON columns decoded.

```python
SEQ_STATES = ("draft", "starting", "running", "paused", "finished", "cancelled")
ACTIVE = ("starting", "running", "paused")
RUN_STATES = ("waiting", "starting", "running", "ended", "failed", "refused", "unknown", "removed", "skipped")
REQUEST_OPS = ("wake", "load-method", "abort")
REQUEST_STATES = ("pending", "delivered", "accepted", "done", "refused", "failed", "expired", "cancelled")
OUTBOX_STATES = ("pending", "sent", "failed")

class cs_instrument:
    get(iid, *, db=None) -> dict | None
        # {"id","name","enabled","lem_machine_uid","settings": cs_settings.from_row(...),
        #  "control_enabled": bool, "trial_until","trial_by",
        #  "qc_only": {"since","by","reason"} | None, "qc_only_ended_at"}
    set_settings(iid, settings: dict, *, db=None) -> None          # JSON of cs_settings.clean(...)
    set_control(iid, on: bool, *, db=None) -> None
    set_trial(iid, until: str | None, by: str | None, *, db=None) -> None
    start_qc_only(iid, *, by: str, reason: str, at: str, db=None) -> bool   # False if already on
    end_qc_only(iid, *, at: str, db=None) -> bool                            # False if not on

class agent_cs:
    record(iid, block: dict, seen: str, *, db=None) -> None
    get(iid, *, db=None) -> tuple[dict | None, str | None]                   # (block, cs_seen)

class sequences:
    create(iid, *, state: str, by: str, method: str | None, carrier: bool = False, at: str, db=None) -> int
    get(seq_id, *, db=None) -> dict | None
    draft_for(iid, *, db=None) -> dict | None
    active_for(iid, *, db=None) -> dict | None
    list_for(iid, *, states: tuple | None = None, limit: int = 20, db=None) -> list[dict]
    update(seq_id, *, db=None, **fields) -> None    # fields among the table's columns; sets updated_at
    delete_draft(seq_id, *, db=None) -> bool        # only state='draft'; deletes its runs too

class runs:
    list_for(seq_id, *, db=None) -> list[dict]      # ordered by position, removed included
    get(run_id, *, db=None) -> dict | None
    replace_all(seq_id, rows: list[dict], *, db=None) -> list[int]   # drafts only: delete+insert, positions 1..n
    insert(seq_id, rows: list[dict], *, at_position: int, db=None) -> list[int]
        # shifts positions >= at_position up by len(rows); rows: {name, kind, vial, vial_pinned,
        #  method, batch_id, added_in_qc_only, note}
    move(seq_id, order: list[int], *, db=None) -> None   # new order of the WAITING run ids; others keep place
    update(run_id, *, db=None, **fields) -> None
    used_vials(seq_id, *, db=None) -> set[int]           # vials of runs not 'removed'
    by_data_file(data_file, *, db=None) -> dict | None
    link_candidates(iid, lab_id, *, db=None) -> list[dict]   # runs of iid's sequences, name = lab_id (NOCASE), started_at not null

class verdicts:
    add(*, sample_id, revision, instrument_id, run_id, qc_name, injection_dt, at, outcome, reason,
        cuts, limits, first: bool, db=None) -> int
    update(verdict_id, *, db=None, **fields) -> None
    first_for_sample(sample_id, *, db=None) -> dict | None
    first_for_run(run_id, *, db=None) -> dict | None
    for_sample(sample_id, *, db=None) -> list[dict]      # every revision's
    latest_first(iid, *, since_local: str | None = None, db=None) -> dict | None   # by injection_dt
    last_pass(iid, *, before_local: str, db=None) -> dict | None
    no_verdict_in_active(*, db=None) -> list[dict]       # first no-verdict verdicts whose run is in an active sequence

class requests:
    add(*, iid, op, args, by, at, expires_at, db=None) -> dict   # id = "csr_" + secrets.token_hex(8)
    get(rid, *, db=None) -> dict | None
    take_next(iid, *, now: str, db=None) -> dict | None
        # oldest 'pending' not expired -> 'delivered' (delivered_at); an 'abort' first
    update(rid, *, db=None, **fields) -> None
    expire(*, now: str, db=None) -> list[dict]           # pending/delivered past expires_at -> 'expired'
    cancel_undelivered(iid, *, except_id: str, db=None) -> int   # abort supersedes
    list_for(iid, *, limit: int = 50, db=None) -> list[dict]
    last_by_op(iid, *, since: str | None = None, db=None) -> dict[str, dict]

class timeline:
    add_many(iid, events: list[dict], *, received_at: str, db=None) -> int   # returns the highest agent_seq stored (dupes ignored)
    list_for(iid, *, since: str | None = None, limit: int = 500, db=None) -> list[dict]
    stats(iid, *, db=None) -> dict     # {"days": int, "runs_started": int, "runs_ended": int, "first_at", "last_at"}
    prune(*, older_than: str, db=None) -> int

class inventory:
    replace(iid, names: list[str], *, seen_at: str, db=None) -> None
    names(iid, *, db=None) -> set[str]

class checklist:
    set(iid, item: int, *, done: bool, by: str | None, at: str, note: str | None = None, db=None) -> None
    get(iid, *, db=None) -> dict[int, dict]

class outbox:
    add(*, at, iid, event, title, body, priority, click, dedupe_key=None, db=None) -> int | None   # None when deduped
    due(*, now: str, limit: int = 20, db=None) -> list[dict]
    sent(alert_id, *, at: str, db=None) -> None
    retry(alert_id, *, next_try_at: str, error: str, db=None) -> None
    failed(alert_id, *, error: str, db=None) -> None
```

## 5. Contracts: agent ↔ hub wire (lane A and lane H)

Bearer token on every call. JSON bodies ≤ 64 KiB (`/events` ≤ 256 KiB). Errors are `{"error": "..."}`. The instrument is always the token's.

**Heartbeat** `POST /api/agent/heartbeat`. Request may add:

```json
"chemstation": {
  "bridge": "ok|disabled|no-chemstation|dde-error|cp-busy-stuck",
  "service": "str|null", "cp_status": "BUSY|READY|null", "acq_status": "str|null",
  "acq_status_since": "YYYY-MM-DDTHH:MM:SS|null", "method_on": 0, "sequence_on": 0,
  "method": "str|null", "data_file": "str|null", "sample": "str|null", "inst_name": "str|null",
  "control_enabled": false, "run": {"id": 417, "state": "starting|running"} ,
  "abort_supported": false, "vial_supported": false,
  "polled_at": "YYYY-MM-DDTHH:MM:SS"
}
```

The hub validates it (`cs_status.clean_block`: unknown keys dropped, strings capped at 200, `bridge` must be one of the five or the block is stored as `{"bridge": "dde-error", "detail": "bad block"}`). The response adds `"cs_config": {"enabled": bool, "instrument": int, "dde_service": str|null} | null` (null when the instrument's `cs_settings` was never saved) and `"cs_sequence": {"id": int} | null` (the active sequence, `starting|running|paused`).

**Events** `POST /api/agent/chemstation/events` with `{"events": [{"seq": int, "at": "local iso", "kind": str, "from": str|null, "to": str|null, "method": str|null, "data_file": str|null, "detail": str|null}]}`, at most 500, `seq` strictly increasing per agent. Kinds: `state, pre-run, post-run, method-loaded, cs-closed, stuck, error, no-injection, external-run`. Answer `{"acked_seq": int}`. The hub treats `stuck`, `error`, `no-injection`, `external-run` as run problems (pause + alert) only when a sequence is active.

**Inventory** `POST /api/agent/chemstation/inventory` with `{"methods": [str, ...]}` (≤ 500, each `valid_method`, others dropped). Answer `{"count": int}`.

**Control** `GET /api/agent/chemstation/control?wait=25` → 200 `{"request": {"id", "op", "args", "issued_by", "issued_at", "expires_at"}}` or 204 after `wait` (1–25) seconds. Ops: `wake` (args `{}`), `load-method` (`{"method"}`), `abort` (`{}`). `POST /api/agent/chemstation/control/<id>` with `{"state": "accepted|done|refused|failed", "detail", "error", "status_after"}` → 200 `{"ok": true}`, or 409 `{"error", "state"}` when the request is cancelled or expired ("do not run"), 404 for another instrument's id.

**Next** `POST /api/agent/chemstation/sequences/<seq_id>/next` with `{"restarted": bool, "status": <chemstation block>}` → 200 `{"decision": "go|hold|stop", "reason": str, "run": null | {"id", "vial", "name", "kind", "method", "data_file", "instrument_name"}, "item": int|null, "lease": [<run>, ...], "lease_expires_at": "UTC iso"|null}`. 404 for a sequence of another instrument or unknown. `run` is non-null only with `go`; `lease` is `[]` unless `go` (same run shape, `gate.lease` order, each with its `data_file` already assigned). **The agent treats everything except a 200 `go` with a run whose fields pass `rules.py` as "start nothing".**

**Run report** `POST /api/agent/chemstation/runs/<run_id>` with `{"state": "started|running|ended|failed|refused|unknown", "at": "local iso", "data_file": str, "error": str|null, "status_after": <block>|null, "offline": bool}` → 200 `{"ok": true, "run_state": str}`. Idempotent (a repeat of the last state is 200). A report whose `data_file` differs from the run's current one is 409 `{"error": "stale attempt"}` (the agent drops it from its outbox). States map onto the run's state: `started`→`starting` (keeps), `running`→`running`, `ended`→`ended`, `failed|refused|unknown` → same name. A report for a `waiting` run that is leased (`leased_at` set) and whose `data_file` matches is accepted (the agent ran it from its lease while the hub was unreachable); `offline: true` sets `sequence_runs.offline`.

**Ingest** `POST /api/ingest` may carry `X-GC-Run: <run_id>` (decimal). The hub links only a run of the token's instrument, and only when the run's `data_file` stem matches the uploaded file's stem or its parent `.D` folder name, else ignores the header.

**Offline lease (spec D17; lane A):** the agent keeps the newest lease in `ledger.db`. It starts the lease's next run only when the hub is unreachable: for 2 minutes since the previous run ended, every `/next` try (hub address and LAN address) failed with a network error, a timeout, any 5xx, or Cloudflare's block page. Any other answer from the hub (any 2xx, any 4xx incl. 401/404) voids the lease (a `go` replaces it). The lease also ends at `lease_expires_at`, on an agent restart, when local consent is off, and at the first run problem or refused/failed start. Nothing is started after the lease's `qc` run. Reports made offline carry `offline: true` and wait in the outbox. The PC sends no alerts (alerts stay hub-only).

**Agent-side guarantees** (lane A tests them): it never asks `/next` while it has a run starting or in flight; it sends every queued outbox item, in order, before it asks `/next` again (offline, the items wait and go first when the hub answers); it sends nothing to ChemStation unless `chemstation.enabled` and `chemstation.control_enabled` are true in `agent.json` (the probe and the poller only read).

## 6. Contracts: hub services (lane H owns; lane U calls the routes)

```python
# sequences.py
class Refused(Exception):              # -> 409 {"error": message, "reason": reason}
    def __init__(self, reason: str, message: str): ...
def save_draft(iid, *, runs: list[dict], method: str | None, by: str, db=None) -> dict      # view of the draft
def discard_draft(iid, *, by: str, db=None) -> None
def check(iid, *, runs: list[dict], method: str | None, db=None) -> dict                    # sequence_rules.check_runs + context
def start(iid, *, by: str, db=None, now: datetime | None = None) -> dict                    # draft -> starting, wake request
def next_for_agent(iid, seq_id, *, restarted: bool, status: dict | None, db=None, now=None) -> tuple[int, dict]
    # a go also computes gate.lease, assigns data files to newly leased runs (leased_at), sets
    # sequences.lease_expires_at, and returns the lease, all in the go's transaction
def lease_view(seq: dict, run_rows: list[dict], *, agent_live: bool, now) -> dict | None
    # {"through_run_id", "through_vial", "run_ids", "expires_at"} when the agent is not live and the
    # lease has not expired, else None; edit_runs refuses remove/move of those runs (Refused "leased")
def report_run(iid, run_id, report: dict, *, db=None, now=None) -> tuple[int, dict]
def pause(seq_id, *, by: str, reason: str, db=None, conn=None) -> dict
def resume(seq_id, *, by: str, db=None) -> dict
def cancel(seq_id, *, by: str, confirm: str, db=None) -> dict
def edit_runs(seq_id, op: dict, *, by: str, db=None) -> dict      # {"insert": {...}} | {"remove": [ids]} | {"move": [ids]}
def resolve_run(seq_id, run_id, *, action: str, by: str, db=None) -> dict
def gate_facts(iid, seq: dict, run_rows: list[dict], *, db, now) -> gate.GateFacts
def view(seq_id, *, db=None, now=None) -> dict    # {"sequence", "runs" (with verdicts), "gate": Decision as dict, "eta", "rack"}
def tick(*, db=None, now=None) -> dict            # starting>2 min -> draft; qc-late alerts; agent-offline alerts; trial expiry; request expiry

# qc_check.py
PAIRING_KEY = "cs_pairing:{iid}"
    # settings_kv JSON {test_name: {"at": iso, "form": "raw"|"corrected", "column": str}}: every LEM
    # target test that has EVER matched on this GC, and how. Written by pairing() whenever a test
    # matches (never removed by a later "unknown"; a "differs" does not remove it either, but
    # run_setup item 5 fails while any test differs). judge() takes forms from it
    # ({test: rec["form"]}); a test never matched -> "corrected" (spec §9).
def limits(iid, *, db=None, now=None, fetch=None) -> qc_gate.QcSpecs | None   # LEM fetch, last good in settings_kv "lem_qc:<uid>"
def on_final(sample_id: int, *, db=None, now=None) -> dict | None   # judge if it is a QC (spec §9 "Which samples")
def rejudge_pending(*, db=None, now=None) -> int
def start_qc_only(iid, *, by: str, reason: str, db=None, conn=None) -> bool
def end_qc_only(iid, *, by: str, resume: bool, db=None) -> dict     # Refused unless newest batch all passed
def run_calibration(iid, *, blank_first: bool, by: str, db=None) -> dict
def run_qc(iid, *, count: int, by: str, db=None) -> dict
def requeue(iid, *, sample_ids: list[int] | None, by: str, db=None) -> dict
def samples_before_fail(iid, verdict: dict, *, db=None) -> list[dict]
def pairing(iid, *, db=None, now=None) -> list[dict]
def view(iid, *, db=None, now=None) -> dict     # GET /api/instruments/<id>/qc

# cs_control.py
def issue(iid, op: str, args: dict, *, by: str, db=None, now=None) -> dict
def wait_for(iid, *, wait_s: float, db=None, clock=time.monotonic) -> dict | None   # threading.Condition per instrument
def report(iid, rid: str, body: dict, *, db=None, now=None) -> tuple[int, dict]

# cs_status.py
def clean_block(raw) -> dict | None
def record_block(iid, block: dict | None, *, db=None, now=None) -> None   # also publishes live "instrument"
def add_events(iid, events: list, *, db=None, now=None) -> int           # returns acked_seq; run problems -> sequences.pause + alert
def set_inventory(iid, names: list, *, db=None, now=None) -> int
def link_sample(conn, iid, sample_id: int, *, run_id: int | None, lab_id: str, injection_dt: str, source_name: str | None) -> int | None
def live_summary(*, db=None, now=None) -> dict    # {iid: {state, since, sequence_id, gate_reason, eta, qc_only}}
def heartbeat_answer(iid, *, db=None) -> dict      # {"cs_config": ..., "cs_sequence": ...}

# alerts.py
def settings(*, db=None) -> dict                   # {"server", "topic", "has_token", "events": {event: bool}}
def save_settings(body: dict, *, by: str, db=None) -> dict
def enqueue(iid: str | None, event: str, facts: dict, *, dedupe_key: str | None = None, db=None, now=None) -> int | None
    # alerts_text.compose; also NotificationStore.add (warning for urgent/high, info otherwise)
class Sender:                                       # thread; retries 30 s, 2 min, 10 min, 30 min, then failed + one notification
    def __init__(self, db, *, post=None, clock=time.time, notifier=None): ...
    def start(self, interval: float = 5.0) -> None
    def stop(self) -> None
    def run_once(self, now: datetime | None = None) -> int
def send_test(*, by: str, db=None) -> dict

# labvision.py
def samples_for_date(day: date, *, db=None, now=None, fetch=None) -> dict   # {"samples": [...], "source", "error"?}

# run_setup.py
def checklist(iid, *, db=None, now=None) -> dict  # {"items": run_setup_rules.items(...), "done": n, "total": 10, "trial": {...}}
def control_ok(iid, *, db=None, now=None) -> tuple[bool, int | None]
def tick_item(iid, item: int, *, done: bool, by: str, db=None) -> dict       # only items 7 and 9
def trial(iid, *, confirm: str, end: bool, by: str, db=None, now=None) -> dict
```

**Locking rule:** every state change to a sequence or its runs happens inside one `store.write_txn(conn)`. `next_for_agent` reads the facts, decides, and marks the `go` run `starting` (attempt + 1, `data_file`) in that same transaction. A failed QC's verdict, QC only on, the pause (`pause_reason="qc-failed"`) and the review notes commit in one transaction (spec §9). Alerts are enqueued **after** the commit (`alerts.enqueue` in a `try`, logged on failure, never raised).

**Live:** `live.KINDS` gains `"sequence"` and `"qc"` (payload `{"instrument_id"}`; normalised like `instrument`). `/api/live` gains `"chemstation": cs_status.live_summary()` (from memory caches refreshed on each heartbeat, event and decision; never a DB read inside `poll`).

## 7. Contracts: routes

All agent routes are under `/api/agent/chemstation/`. `web_auth.route_class` treats that prefix as `open` (`AGENT_CS_PREFIX`), `app._NON_ACTIVITY_PATHS` checks it as a prefix, and the handlers authenticate with `ingest_api._authenticate()`. `tests/test_route_fates.py` keeps its exact `OPEN_ROUTES` set for everything else and adds `OPEN_PREFIXES = ("/api/agent/chemstation/",)`. A new test (`tests/chemstation/test_agent_routes_auth.py`) calls every route under the prefix with no token (401), a bad token (401) and another instrument's ids (404).

| Route | Methods | Auth | Handler → service |
|---|---|---|---|
| `/api/agent/chemstation/events` | POST | open (token) | `cs_status.add_events` |
| `/api/agent/chemstation/inventory` | POST | open (token) | `cs_status.set_inventory` |
| `/api/agent/chemstation/control` | GET | open (token) | `cs_control.wait_for` |
| `/api/agent/chemstation/control/<request_id>` | POST | open (token) | `cs_control.report` |
| `/api/agent/chemstation/sequences/<int:seq_id>/next` | POST | open (token) | `sequences.next_for_agent` |
| `/api/agent/chemstation/runs/<int:run_id>` | POST | open (token) | `sequences.report_run` |
| `/instruments/<iid>/run` | GET | session | page `run.html` |
| `/instruments/<iid>/run-setup` | GET | session | page `run_setup.html` |
| `/api/instruments/<iid>/chemstation` | GET | session | status block, age, live, time in state |
| `/api/instruments/<iid>/chemstation/timeline` | GET | session | `cs_store.timeline.list_for` |
| `/api/instruments/<iid>/chemstation/requests` | GET | session | `cs_store.requests.list_for` |
| `/api/instruments/<iid>/sequences` | GET | session | list + draft |
| `/api/sequences/<int:seq_id>` | GET | session | `sequences.view` |
| `/api/instruments/<iid>/qc` | GET | session | `qc_check.view` |
| `/api/instruments/<iid>/run-setup` | GET | session | `run_setup.checklist` |
| `/api/labvision/samples` | GET | session | `labvision.samples_for_date` |
| `/api/sequences/check` | POST | session | `sequences.check` (no side effects) |
| `/api/admin/instruments/<iid>/chemstation/settings` | POST | session + admin body | settings, `control_enabled` |
| `/api/admin/instruments/<iid>/run-setup/tick` | POST | session + admin body | `run_setup.tick_item` |
| `/api/admin/instruments/<iid>/run-setup/trial` | POST | session + admin body | `run_setup.trial` |
| `/api/admin/instruments/<iid>/draft` | POST | session + admin body | `sequences.save_draft` |
| `/api/admin/instruments/<iid>/draft/discard` | POST | session + admin body | `sequences.discard_draft` |
| `/api/admin/instruments/<iid>/draft/start` | POST | session + admin body | `sequences.start` |
| `/api/admin/instruments/<iid>/chemstation/abort` | POST | session + admin body | `cs_control.issue(abort)` |
| `/api/admin/instruments/<iid>/qc-only/start` | POST | session + admin body | `qc_check.start_qc_only` |
| `/api/admin/instruments/<iid>/qc-only/end` | POST | session + admin body | `qc_check.end_qc_only` |
| `/api/admin/instruments/<iid>/qc-only/run-calibration` | POST | session + admin body | `qc_check.run_calibration` |
| `/api/admin/instruments/<iid>/qc-only/run-qc` | POST | session + admin body | `qc_check.run_qc` |
| `/api/admin/instruments/<iid>/qc-only/requeue` | POST | session + admin body | `qc_check.requeue` |
| `/api/admin/sequences/<int:seq_id>/pause` | POST | session + admin body | `sequences.pause` |
| `/api/admin/sequences/<int:seq_id>/resume` | POST | session + admin body | `sequences.resume` |
| `/api/admin/sequences/<int:seq_id>/cancel` | POST | session + admin body | `sequences.cancel` |
| `/api/admin/sequences/<int:seq_id>/runs` | POST | session + admin body | `sequences.edit_runs` |
| `/api/admin/sequences/<int:seq_id>/runs/<int:run_id>/resolve` | POST | session + admin body | `sequences.resolve_run` |
| `/api/admin/alerts/settings` | POST | session + admin body | `alerts.save_settings` |
| `/api/alerts/settings` | GET | session | `alerts.settings` (topic shown, token never) |
| `/api/admin/alerts/test` | POST | session + admin body | `alerts.send_test` |

Admin routes use `ingest_api._admin_body()` and `web_auth.actor()` for `by`. Typed confirms compare `confirm.strip().casefold()` with the instrument's display name casefolded. Answers: 200 with the changed object; 409 `{error, reason}` for `sequences.Refused`; 400 for a bad argument; 404 for an unknown id.

## 8. Integration critic checklist (lane R runs it)

The integration critic gets the merged branch and this section, and answers each with evidence (a test name or a code line):

1. Can any path start a vial without a `go` from `gate.decide`? (agent `runner.py`, `executor.py`, `ops.py`)
2. Can a hub payload reach a DDE command string? (`ops.py` is the only builder; the AST test)
3. Is every hold in §10 reachable and does each have a way out on the run page?
4. Does a lost run report hold the gate (`run-in-progress`) until the outbox delivers it?
4b. With the hub unreachable, can the agent start anything after the lease's QC, or start a lease at all after any hub answer (hold, 401, 404)? Do offline reports arrive in order and get accepted?
5. Do the verdict, QC only, pause and review notes commit together, and the alert only after?
6. Are Lab IDs and customer names absent from every ntfy body? (`alerts_text` test with hostile facts plus a grep of the outbox in the e2e test)
7. Do v8.3.0's store and agent run against v5 and the new heartbeat answer? (frozen-store test, agent compat test)
8. Does rolling back to v8.3.0 mid-sequence stop the GC after the current run? (old hub 404/401 on `/next` → no go)
9. Are the new routes all in the route-fate table with the right auth class?
10. Do all pages pass the Selenium smoke at 1366×768, 1440×900 and 390 px in both themes?

## 9. Phase-0 constants (lane A)

Two ChemStation facts are unknown until the probe runs on GC-2 (spec §21 items 2 and 3): the vial variable and the abort command. `ops.py` defines `VIAL_VARIABLE = None` and `ABORT_COMMAND = None`. While either is `None`, its op refuses with `"not confirmed on this ChemStation yet (phase 0)"`, the heartbeat reports `vial_supported`/`abort_supported` false, and the run setup page shows item 9 as blocked by phase 0. A v9.0.x patch sets them once the probe and a supervised try confirm them. Nothing else waits on them: the read-only bridge, the timeline, sequences, QC verdicts, QC only, alerts and pages all work in v9.0.0.

### 9.1 Phase 0 findings (2026-12-03, GC-2)

From the GC-2 PC's phase 0 report and the coordinator's reading of its HPCORELOG.

- **Reading ChemStation over DDE crashes it.** v9.0.0's probe (normal user, ChemStation open and idle) connected; its first request, SYSTEM `Topics`, timed out (`DMLERR_DATAACKTIMEOUT`, 0x4002) and every later one found no server: ChemMain.exe 1.167.13.0 had died with an access violation (c0000005, fault module unknown, offset 0x83EC8B55, i.e. the x86 prologue bytes `55 8B EC 83` used as an address). Reproduced twice (10:41, 11:00); HPCORELOG has nothing between 10:33:44 and the restart at 10:41:47. Suspects (untested): the Unicode client (`DdeInitializeW`) against an ANSI-era DDE server; the SYSTEM `Topics` request itself. Suggested next test, supervised and with no sequence loaded: an ANSI (`DdeInitializeA`) client that reads only `CPNOWAIT` `ACQSTATUS$`. About 13 older ChemMain.exe crashes since June 2026 have a different signature (not the probe).
- **v9.0.1 locks the bridge off** until a supervised phase 0 proves a safe reader: the hub refuses `bridge_enabled: true` and any `dde_service` and never sends an agent `enabled: true` (`cs_rules.BRIDGE_LOCKED`); the agent never starts the bridge and `DdeTransport` refuses before `DdeInitializeW` (`chemstation.rules.BRIDGE_LOCKED`); the probe only reads files. The lock persists past a rollback: the hub stores every GC's settings off at start (`cs_status.enforce_bridge_lock`) and tells every GC "off" (even one never saved), each agent writes `chemstation.enabled` false into agent.json, and a rollback to v9.0.0 needs "Roll back anyway" (`rollback_api.bridge_lock_reason`).
- **Service name (Q1):** not in win.ini (GC-2's has no `[PCS]` sections). It is in `C:\Windows\ChemStation.ini` (UTF-16 LE with a BOM), `[PCS,1]`, key `_DDEOnLine` (capital L); `_DDEOffLine=` is empty. It changes at every ChemStation start (`hpcore12856`, then `hpcore23360`): apparently `hpcore<PID>`, so a saved `dde_service` goes stale at the next restart. The bridge's own lookup still reads only win.ini: it must not read ChemStation.ini before the crash is understood.
- **Instrument name:** GC-2's ChemStation calls it **`D7096`** (`InstName`). The hub sends the GC's display name unless `cs_inst_name` is set, so run setup item 2 will offer "Use 'D7096'".
- **Paths (`[PCS,1]`):** `_SEQPATH$=C:\CHEM32\1\SEQUENCE\`, `_METHPATH$=C:\Chem32\1\METHODS\`, `_DATAPATH$=C:\Chem32\1\DATA\`. After a restart ChemStation loads `_SEQFILE$` (`DEF_GC1.S`).
- **CDF (Q4, where):** inside each run's `.D` folder, named after it (`049F4901.D\049F4901.CDF`), written about 2 min after the run's report and about 13 min after injection. Whether names like `GC2_R000417` are allowed is still open.
- **Revision (Q7, GC-2's side):** ChemStation B.04.03-SP1 [87] (ChemStation.ini `REV=B.04.03`); Agilent 6890, firmware A.03.08.
- **States (Q8), from HPCORELOG's AcqSetNewAcqCpStatus, 2026-11-26 to 12-03:** per run RUN about 11.6 min, POSTRUN about 2 min, PRERUN (seconds), NOTREADY about 5.2 min (the oven cooling), PRERUN about 1.7 min, then RUN. Counts: PRERUN 161, NOTREADY 86, RUN 74, POSTRUN 74, STANDBY **0**. So NOTREADY while the oven cools (yes), and **PRERUN means ready when idle**: after the sequence ended (10:33:44) ChemStation sat in PRERUN, idle and ready, until the crash.
- **Must fix before the bridge is unlocked (not changed in v9.0.1):** the poller's `not_ready()` treats PRERUN with `_MethodOn` 0 as "idle and not ready" (spec §4's wait rule), so the runner would raise a false "stuck" event `stuck_minutes` (10) after every sequence; and run-vial's precondition starts a vial only at STANDBY (`run_started` checks it left STANDBY), which GC-2's log never showed. Confirm what `ACQSTATUS$` itself reads when idle once a safe reader exists (the log's names may differ from the DDE variable's).
- **v9.1: fixed by the log rules** (spec §24). The log bridge (`agent/gc_agent/chemstation/logrules.py`) replaces the poller's `not_ready()` for reading: stuck only while a sequence is on (RUN 25, POSTRUN 10, NOTREADY 15 min, PRERUN `stuck_minutes`), PRERUN or NOTREADY with no sequence is idle (Ready), never stuck. The DDE poller and its `not_ready()` stay in the code, unused while DDE is locked; they must take the same rule before DDE is ever unlocked.

## 9b. Contracts: version rollback (lane V, spec D18)

**Updater side** (`coa-reviewer/deploy/updater/updater.py`, shared with COA Reviewer; deployed by copying the file to `C:\ASAPApps\updater\` on ASAPSV1, never by a tag):

- Every supervision tick it writes `<app data>\releases.json` atomically: `{"current": "v9.0.0", "previous": "v8.4.0" | null, "installed": ["v9.0.0", "v8.4.0", ...] (newest first), "held": [...], "written_at": <epoch s>, "updater": 2}`. `previous` = `rollback_target(...)`: the most recent release in the updater's switch history (`release-history.json`, the previous live release appended on every successful switch or rollback, newest last, at most 10) that is installed, older than the current one (never a newer release) and not held; with no usable history, the newest installed release whose semver is older than `current` and not held; `null` when none (lane V review ruling).
- It honours `<app data>\rollback-requested` (JSON `{"from", "to", "by", "at"}`) each tick, after `honour_switch_request`: refused unless fresh (`MAX_REQUEST_AGE_SECONDS`), not paused, no switch under way, `from` == the running release and `to` == `rollback_target(...)` (so a stale or replayed request never rolls back twice). Claimed by rename to `rollback-accepted` or `rollback-refused` (with `why`), exactly like `switch-requested`. Accepted: `hold_tag(current)`, then `switch(app, to, force=True)` (which health-checks and reverts itself if `to` won't start).
- COA Reviewer is unaffected: it never writes `rollback-requested`, and `releases.json` is just one more file in its data folder.

**Hub side** (gc-hub):

```python
# restart_update.py
RELEASES_FILE = "releases.json"
ROLLBACK_FILE, ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE = (
    "rollback-requested", "rollback-accepted", "rollback-refused")
RELEASES_MAX_AGE_SECONDS = 120     # older: the updater isn't running (or is an old copy)
def releases(data_dir, *, now: float) -> dict | None   # the parsed file + "age_seconds"; None if absent/bad
def rollback_available(rel: dict | None, current_version: str, *, now: float) -> tuple[str | None, str | None]
    # (target tag, None) or (None, reason in plain words): no file -> "The server's updater can't roll back
    # from here yet (it needs the v9 copy, see DEPLOY.md)."; stale; current mismatch; previous null ->
    # "No earlier version is installed on the server."
def write_rollback_request(data_dir, *, from_tag: str, to_tag: str, by: str, now: float) -> bool  # False if one is pending
def read_rollback_outcome(data_dir) -> dict | None     # {"state": "accepted"|"refused", "why"?, ...}
def withdraw_rollback_request(data_dir) -> bool
# clear_switch_files() also clears the three rollback files at start-up
```

Routes (session + `ingest_api._admin_body()`, the cross-site guard, like Restart & install): `GET /api/admin/hub/rollback` (session) → `{"current", "target", "reason", "busy": [...], "sequences": [{instrument, state}], "pending": bool, "outcome"}`; `POST /api/admin/hub/rollback` `{password, confirm}` (`confirm` must equal the target tag, case-insensitive, with or without the `v`) → 202 `{"state": "requested", "target"}`, 409 `{error}` when not available, busy (the same reasons Restart refuses for) or already pending. The page polls the GET: `accepted` → "Rolling back: the hub restarts as v8.4.0 within a minute"; `refused` → the updater's reason; nothing claimed after `PICKUP_SECONDS` → the hub withdraws the request and says the updater didn't answer. An active sequence does not block a rollback; the confirm dialog says which GC is running and that it stops after the run in progress.

## 9c. Contracts: LEM-down vetting (lane W, spec D19, §23)

- **Schema** (v5 is unreleased, so these join the v5 step; `REQUIRED_COLUMNS` too): `samples.vetting_hold INTEGER NOT NULL DEFAULT 0`, `samples.vetted_at TEXT`, `samples.vetted_by TEXT`, `samples.vetting_approval_id INTEGER`; table `vetting_approvals(id INTEGER PRIMARY KEY, instrument_id TEXT NOT NULL, approved_at TEXT NOT NULL, approved_by TEXT NOT NULL, comment TEXT NOT NULL, sample_ids TEXT NOT NULL, qc_sample_id INTEGER, qc_outcome TEXT, qc_overridden INTEGER NOT NULL DEFAULT 0)` (not purged: it is the audit; `sample_ids` is JSON); `instruments.vetting_since TEXT`, `instruments.vetting_by TEXT`, `instruments.vetting_reason TEXT`, `instruments.vetting_ended_at TEXT`. `store.EVENT_KINDS` gains `vetting_on`, `vetting_off`, `vetting_approved`. `store.GATE_SQL` = `status='final' AND (backfill=0 OR released_at IS NOT NULL) AND (vetting_hold=0 OR vetted_at IS NOT NULL)`; every user of the gate (`samples.is_gated`, exports, `app._gate_reason`, QBench upload, sample lists that show "sent"/"held") follows it; `_gate_reason` gives "Waiting for approval: LEM wasn't reading this GC (Vetting page)".
- **`vetting.py`** (service): `status(iid) -> dict`, `turn_on(iid, *, by, reason, since=None)`, `turn_off(iid, *, by)`, `check_lem(*, db, now, fetch=None)` (called by `cs_ticker` every 60 s: auto on/off per the spec, using LEM's machine `live` and `last_poll` — `lem_machines` gains a parser for those two fields), `hold_on_final(conn, sample_row)` (called inside the pipeline's final-revision transaction: sets `vetting_hold` when vetting is on for the GC or the injection time is at/after `vetting_since`), `batches(iid, *, db) -> list` (held samples grouped by covering QC, each with the QC's verdict/cuts/limits), `approve(sample_ids, *, by, comment, override_qc, db)` (`by` = the signed-in person's name from `web_auth.current_name()`, refused 403 when there is none; `comment` required 3–500 chars; one transaction: a `vetting_approvals` row, then vetted_at/by/approval_id on each sample, then export rows like `pipeline.release_backfill`; refused 409 `qc` without `override_qc` when the batch's QC failed or wasn't judged), `sent_before(iid)`.
- **Routes**: `GET /vetting` (page), `GET /api/vetting` (all GCs: status, batches, sent-before), `POST /api/admin/instruments/<iid>/vetting` (`{password, on: bool, reason}`), `POST /api/vetting/approve` (`{sample_ids, comment, override_qc?}`; session with a named person — no admin password; the cross-site guard applies); route fates (session; admin body).
- **Live/alerts**: live kind `vetting` (payload `{instrument_id}`), `/api/live` gains `vetting: {iid: {on, waiting}}`; alerts_text events `vetting-on` (high), `vetting-off` (default); the sidebar shows "Vetting · N waiting" while N > 0.
- **Tests**: the gate (held → no export row, QBench refused; approved → export row appended once; a sample both backfill and held needs both), the pipeline hook (in the final transaction; reprocess keeps the hold/approval), auto on/off rules (never off while waiting; `since` from `last_poll`), batching (covering QC, QC failed/not judged needs "approve"), the routes (auth, confirm), the page (Selenium: batches, approve, both themes, 390 px), v8.4.0 rollback warning in DEPLOY.md.

## 10. Lane plan index

- [ ] `2026-12-01-v9/lane-S-store.md`
- [ ] `2026-12-01-v9/lane-P-pure.md`
- [ ] `2026-12-01-v9/lane-A-agent.md`
- [ ] `2026-12-01-v9/lane-J-js.md`
- [ ] `2026-12-01-v9/lane-H-hub.md`
- [ ] `2026-12-01-v9/lane-U-pages.md`
- [ ] `2026-12-01-v9/lane-V-rollback.md`
- [ ] `2026-12-01-v9/lane-W-vetting.md`
- [ ] `2026-12-01-v9/lane-R-release.md`
