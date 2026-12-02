# Lane A: Agent ChemStation bridge — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §3.1/§5/§9 contracts first.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development (or superpowers:executing-plans). Steps use `- [ ]` checkboxes. Work in your own worktree off `feat/chemstation-bridge`. Every test command is run from the worktree root with `set -o pipefail`; gate every push on pytest's own exit status.

**Design of record:** spec `docs/superpowers/specs/2026-12-01-chemstation-bridge-sequences-qc-design.md` §4, §5, and the agent rows of §15, §17, §18, §19.

**Hard constraints for every file in this lane**

- The agent runs on the GC PCs' Python, **3.9 or newer**, on Windows; CI runs `tests/agent` on Ubuntu and Windows, Python 3.9 and 3.14 (`.github/workflows/agent-ci.yml`). So: `from __future__ import annotations` in every module, no `X | None` outside annotations, no `match`, no `zip(strict=)`, no `dict | dict`. `tests/agent/test_agent_compat.py` already parses every `agent/**/*.py` with `feature_version=(3, 9)` and checks imports are stdlib or `gc_agent`; `tests/fakes/fake_chemstation.py` must follow the same rules (it runs in the same CI).
- Stdlib only. `ctypes.windll`/`WinDLL` is touched only inside `dde._load_api()`, so the package imports on macOS and Linux.
- Never `import app` or any hub module from the agent or its tests.

## Contract notes

Each problem or ambiguity found while planning, and what this lane does about it. Items marked **(seam)** need lane H/P/R to read them; the integration critic checks them.

1. **Shared rules case file may not exist yet.** Lane P writes `tests/fixtures/chemstation/name_rules.json` in the same wave. `tests/agent/test_cs_rules.py` runs its own inline cases always and runs every case of the shared file when present; it **skips** (with the reason) only while the file is absent. "Lane A done when" requires that test to run without a skip after lane P merges.
2. **Vial bound.** The `go` carries no tray size, so the agent checks `vial` with `rules.valid_vial(vial, rules.TRAY_MAX)` (150). The hub enforces the GC's real `tray_size`.
3. **`stuck_minutes`** is the hub's per-GC setting, but master §5's `cs_config` has only `enabled|instrument|dde_service`. The agent uses its own default **10** (`runner.STUCK_MINUTES`) and, if the heartbeat's `cs_config` also carries `stuck_minutes` (an int 2–120), uses that value **in memory only** (never written to `agent.json`). **(seam: lane H may add `stuck_minutes` to `cs_config`; nothing breaks if it doesn't.)**
4. **The heartbeat always carries the `chemstation` block**, with `bridge: "disabled"` (all status fields null) while `chemstation.enabled` is false, so the hub can tell a v9 agent with the bridge off from an older agent. The existing `test_heartbeat_payload_has_exactly_the_contract_keys` gains `"chemstation"`. A v8.3.0 hub ignores the key (`ingest_api._heartbeat_values` reads only its own fields). **(seam: lane P's run-setup item 1 must not count a block whose `bridge` is `"disabled"`.)**
5. **"Ended"** is `_MethodOn` 0 with ACQSTATUS$ `STANDBY` **or `NOTREADY`** after the run reached RUN. Spec §5 step 4 says "back in STANDBY", but D6 ("the verdict lands during the oven cooldown") and §5's stuck rule ("idle and not ready … after the previous run ended") both put the cooldown NOTREADY *after* "ended". Phase 0 (spec §21 item 8) confirms the cooldown state.
6. **No injection** (spec §5 events) raises the `no-injection` event **and** reports the run `failed` with an error starting `no injection:` (not `ended`), so the gate holds `needs-a-person` even if the event were lost.
7. **A held `go` never starts late.** While a `go` waits for ready (cooldown), the runner gives up after `stuck_minutes`: it raises `stuck` and reports the run `refused` (`not ready for N min: …`). An `abort` request cancels a held `go` (reported `refused`, `aborted before it started`), with nothing sent to ChemStation.
8. **Run problems on the agent's own run:** ChemStation going to ERROR/BREAK during the run → `failed`; ChemStation not answering DDE for `stuck_minutes` during the run → `unknown`; RunMethod sent but ACQSTATUS$ still STANDBY after 60 s → `failed` (`did not start …`); a run aborted through `abort` → `failed` (`aborted (<by>)`) once ChemStation is idle.
9. **Lost `go` answer (seam).** If the hub marks a run `starting` and its answer never reaches the agent (a 10 s timeout), the agent knows no run and reports nothing; the gate then holds `run-in-progress` for ever. **Lane H should turn a run that stays `starting` with no `started` report for a few minutes into `unknown` (needs a person).** The agent cannot fix this side.
10. **`X-GC-Run` and the `.D` folder (seam).** The hub sees only the basename (`X-GC-Filename`), so it cannot check "its parent `.D` folder name" (master §5 Ingest). When the agent's match came from the parent folder (a CDF inside `<data_file>.D`), it also sends **`X-GC-Run-Folder: <data_file>.D`** (URL-quoted). Old hubs ignore it. **Lane H must read `X-GC-Run-Folder` for its folder check**, or trust the header when the stem check fails.
11. **`instrument_name` (seam).** Coordinator ruling: the interlock compares `_InstName$` with the `go`'s `instrument_name` trimmed and casefolded (`" gc 2 " == "GC 2"`), and the hub's run setup item 2 uses the same comparison (agent side: `ops._same_name`). Lane H must send the name ChemStation reports (the block's `inst_name`), not the hub's display name, or every vial is refused.
12. **Outbox answers:** 2xx delivered; **409 dropped** (run report: stale attempt; control report: request cancelled or expired); **400, 404, 413 dropped** with an ERROR log line (the hub will never take it; its run stays unsettled there, which holds the gate: fail closed); **401, 403, 429, 5xx, timeouts, network errors and Cloudflare blocks keep the item** (backoff 5 s doubling to 300 s). Event rows are capped at 10,000 (oldest events pruned with a WARNING); run and control reports are never pruned.
13. **Control requests:** the agent POSTs `accepted` **synchronously** and runs the op only on HTTP 200; a 409, any other status or a network error means it does not run (the hub expires it). Final `done|refused|failed` reports go through the outbox. `wake` needs no consent and is never a phase-0 refusal. A `wake` carries no sequence id, so it also asks the main loop for an immediate heartbeat (to learn `cs_sequence`) and clears a previous `stop`.
14. **Abort:** cancels a held `go` first; if ChemStation is not running, reports `done` (`nothing was running`); else sends `ABORT_COMMAND` and reports `done` when ChemStation is idle within 120 s, `failed` otherwise. With `ABORT_COMMAND = None` it is `refused` with the phase-0 text (master §9).
15. **Phase 0 refuses before anything is sent:** with `VIAL_VARIABLE = None` a `go` is reported `refused` (`not confirmed on this ChemStation yet (phase 0)`) before the method is loaded or any read-only interlock is evaluated.
16. **Inventory is this lane's:** the methods are the `*.M` folders in `_MethPath$` (a lower-case `.m` is normalised to `.M`; other invalid names dropped; at most 500), queued in the outbox at bridge start and when the list changes (checked every 10 minutes); a pending inventory item is replaced, not stacked.
17. **Hook events vs polled events:** the hook log (optional) gives `pre-run`, `post-run`, `method-loaded`, `cs-closed`. While a hook log file exists, the poller does not raise its own `method-loaded`/`cs-closed` (no duplicates). On first sight of a hook log the reader starts at its end (no history).
18. **win.ini** is read with a tolerant line reader, not `configparser`: win.ini can have lines before the first section, duplicate sections and `%` signs, which `configparser` refuses or interpolates. BOMs (UTF-16, UTF-8) are honoured; otherwise cp1252.
19. **Execute encoding** is `dde.EXECUTE_ENCODING = "cp1252"` (CF_TEXT bytes plus NUL) on a Unicode DDEML instance; every command is ASCII by construction. **Verify in phase 0**; if ChemStation ignores commands, a v9.0.x patch flips the constant to `"utf-16-le"`.
20. **A bad `chemstation` block never stops uploads.** `config.validate()` fills defaults but does not raise for it; `config.chemstation(cfg)` raises `ConfigError` naming the field, and the agent then keeps the bridge off and shows the message in `last_error`.
21. **Errors:** the transport adds `DdeNoServer(DdeError)` (no server for the service/topic, or it died) so the block can say `no-chemstation` rather than `dde-error`. `transport.check_execute` only allows `(CPWAIT, wait=True)` and `(CPNOWAIT, wait=False)`, which gives the `wait` argument one meaning.
22. **`started`** is reported once RunMethod was accepted by DDE; `failed` (`did not start`) may follow 60 s later.
23. **`restarted: true`** is sent on every `/next` of a process until one of them gets an HTTP 200.
24. **`/next` answer shape:** unknown top-level keys are tolerated; `run` must have exactly the seven keys of master §5 plus valid values (`id` positive int, `vial`, `name`, `kind` in the five run kinds, `method`, `data_file`, `instrument_name` a 1–200 character string without control characters), else nothing starts. A `data_file` this agent already used is also refused (start nothing).
25. **Self-update waits** only for the hourly/sha-mismatch update while a run is starting or in flight. A person's Restart/Quit and the hub's `restart` command are not delayed (the run is then reported `unknown` after the restart, spec §18).
26. **Data file already on disk:** when `_DataPath$` is a readable folder and `<data_file>.D` already exists there, `run-vial` refuses (nothing overwritten).
27. **Offline lease (spec D17, rev 3) — what counts (seam).** "Unreachable" is a `NetworkError` (refused, reset, DNS, TLS, or a timeout; `HubClient` has already tried `lan_url` for these) or an HTTP 5xx or Cloudflare block page, for which `HubClient.cs_post` now also tries `lan_url` once (master: "hub address and LAN address"; other agent calls keep today's network-error-only fallback). Every `/next` answer that is not unreachable voids the lease (a `go` replaces it); so does any 4xx on an outbox delivery (e.g. a rolled-back hub's 401 on a run report); an outbox 2xx neither voids nor counts. A heartbeat naming another or no sequence voids it; a successful heartbeat alone does not (it would void every lease within 30 s of its `go`). A lease run starts only when nothing is held or in flight, at least 120 s after the previous run **ended** (a `failed`, `refused` or `unknown` run voids the lease instead), and the latest try at the hub was unreachable. The poller's problem events (`stuck`, `error`, `no-injection`, `external-run`) void it in the bridge; the runner's own do in the runner. Lane H: offline reports can arrive many minutes late, all at once, in run order.
28. **`offline: true`** is sent only on the reports of runs started from the lease; the `go` run's own reports say `false` even when they waited in the outbox while the hub was down. Every run report carries the `offline` key. **(seam: lane H sets `sequence_runs.offline` from it.)**
29. **A lease is checked on arrival:** every run must pass `check_run`; no repeated id or data file (the `go` run's included); at most 50; cut after its first `qc` (and empty when the `go` run is a `qc`); `lease_expires_at` must be a UTC ISO time (`Z`, `+00:00`, `+0000` or no zone), and its expiry is capped at 12 h after arrival. A bad lease is dropped (logged) and the `go` itself still runs.
30. **The lease is kept in ledger.db** (kv `cs_lease`, JSON) as master §5 asks, but every new `Runner` (an agent restart, or the bridge turned off and on) clears it first, per D17.
31. **The PC sends no alerts** (D7, D17): nothing in lane A talks to ntfy.

## Files

**Create**

| Path | What |
|---|---|
| `agent/gc_agent/chemstation/__init__.py` | Package docstring only |
| `agent/gc_agent/chemstation/rules.py` | Master §3.1 rules (agent copy) |
| `agent/gc_agent/chemstation/transport.py` | `Transport`, `DdeError`, `DdeTimeout`, `DdeNoServer`, topics, argument checks |
| `agent/gc_agent/chemstation/dde.py` | `DdeTransport` over DDEML (ctypes, lazy) |
| `agent/gc_agent/chemstation/poller.py` | `read_status`, state predicates, `Watcher`, `list_methods`, `HookLog` |
| `agent/gc_agent/chemstation/probe.py` | win.ini reader, `python -m gc_agent.chemstation.probe` |
| `agent/gc_agent/chemstation/ops.py` | The allowlist; the only command builder |
| `agent/gc_agent/chemstation/outbox.py` | `Outbox` (cs_outbox) and `RunStore` (cs_runs) |
| `agent/gc_agent/chemstation/runner.py` | `parse_next`, `Runner` |
| `agent/gc_agent/chemstation/executor.py` | `Executor` |
| `agent/gc_agent/chemstation/bridge.py` | `Bridge`, `disabled_block` |
| `agent/gc_agent/chemstation/control.py` | `ControlPoller` |
| `agent/gc_agent/chemstation/hooks/asap_hooks.mac` | ChemStation hook macro (verify in phase 0) |
| `tests/fakes/__init__.py`, `tests/fakes/fake_chemstation.py` | The fake ChemStation |
| `tests/agent/cs_kit.py` | Shared builders for the runner/executor/bridge tests |
| `tests/agent/test_cs_rules.py`, `test_cs_transport.py`, `test_cs_fake.py`, `test_cs_dde.py`, `test_cs_poller.py`, `test_cs_watcher.py`, `test_cs_probe.py`, `test_cs_ops.py`, `test_cs_ops_ast.py`, `test_cs_ledger.py`, `test_cs_client.py`, `test_cs_outbox.py`, `test_cs_runstore.py`, `test_cs_runner_answers.py`, `test_cs_runner.py`, `test_cs_runner_go.py`, `test_cs_runner_problems.py`, `test_cs_runner_restart.py`, `test_cs_lease.py`, `test_cs_executor.py`, `test_cs_hooklog.py`, `test_cs_bridge.py`, `test_cs_control.py`, `test_cs_config.py`, `test_cs_sender.py`, `test_cs_core.py`, `test_cs_tray.py`, `test_cs_package.py`, `test_cs_compat.py`, `test_cs_agent_e2e.py` | Tests |
| `tests/agent/dde_server_win.py`, `tests/agent/test_cs_dde_server.py` | Optional Task A35 (Windows DDEML server) |

**Modify**

| Path | Change |
|---|---|
| `agent/gc_agent/ledger.py` | `cs_outbox`, `cs_runs` tables in `_SCHEMA`; `Ledger.txn()` |
| `agent/gc_agent/client.py` | `NEXT_TIMEOUT`, `CONTROL_READ_TIMEOUT`, `CS_TIMEOUT`, `cs_post`, `cs_events`, `cs_inventory`, `cs_control_wait`, `cs_control_report`, `cs_next`, `cs_run_report`; `ingest(..., run_id=None, run_folder=None)` |
| `agent/gc_agent/sender.py` | `Sender(..., run_for=None)` adds `X-GC-Run` |
| `agent/gc_agent/config.py` | `CS_DEFAULTS`, `chemstation()`, `apply_cs_config()`, `set_chemstation_key()`; `validate()` fills the block |
| `agent/gc_agent/core.py` | Bridge/control threads, heartbeat block, `cs_config`/`cs_sequence`, self-update waits, tray actions |
| `agent/gc_agent/tray.py` | Allow remote control toggle, ChemStation status line |
| `agent/build_package.py` | Ship `*.mac` under `gc_agent/` |
| `tests/agent/conftest.py` | `tests/` on `sys.path`; `cs` and `phase0_done` fixtures |
| `tests/agent/fakehub.py` | The six chemstation routes, heartbeat `cs_config`/`cs_sequence`, `legacy_v8`, `go_down("refused" \| "502")`/`come_back()` |
| `tests/agent/test_agent_core.py` | `HB_KEYS` gains `chemstation` |
| `tests/test_release_package.py` | The `.mac` and `bridge.py` are required in the hub release |

## Conventions used below

- Test command form: `python -m pytest -p no:cacheprovider <path> -q`, where `python` is the project's interpreter (on Ryan's Mac only `python3` is on the PATH: use `python3`). "Expected: FAIL" steps must be run and must fail for the stated reason.
- The agent suite needs `python -m pip install pytest pystray Pillow` (what agent-ci installs). Without pystray/Pillow, 22 existing installer tests (`test_agent_installer.py`, `test_agent_integ_sidecar.py`) fail before this lane starts; that is the environment, not this lane.
- **Pre-checked while planning:** every task's code below was assembled in order in a scratch copy of the worktree and each step's run command was executed: each "Expected: FAIL" failed and each "Expected: PASS" passed, and at the end `tests/agent` passed whole on Python 3.9.6 and 3.14 (779 passed, 5 skipped: platform skips and the lane-P case file). The planted-failure checks in Tasks A12, A33 and A34 were run too.
- Commits: `git add <exact paths>` then `git commit -m "v9 A: <what>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.
- `clock` is `tests/agent/conftest.py`'s `FakeClock` (callable, `.advance(s)`); `hub` is the `FakeHub` fixture.

---

### Task A1: The package and rules.py

**Files:**
- Create: `agent/gc_agent/chemstation/__init__.py`, `agent/gc_agent/chemstation/rules.py`
- Test: `tests/agent/test_cs_rules.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_rules.py`:

```python
"""rules.py: the same name, file and vial rules as the hub's cs_rules.py
(master §3.1), pinned by lane P's shared case file."""
import json
from pathlib import Path

import pytest

from gc_agent.chemstation import rules

REPO = Path(__file__).resolve().parents[2]
CASES = REPO / "tests" / "fixtures" / "chemstation" / "name_rules.json"

CHECK = {
    "method": rules.valid_method,
    "sample_name": rules.valid_sample_name,
    "data_file": rules.valid_data_file,
    "dde_service": rules.valid_dde_service,
    "instrument_number": rules.valid_instrument_number,
}

INLINE = {
    "method": [["DIESEL.M", True], ["D2887_V2.M", True], ["A" * 32 + ".M", True],
               ["A" * 33 + ".M", False], ["diesel.m", False], ["DIESEL", False], [".M", False],
               ["DI ESEL.M", False], ['D"X.M', False], ["DIESEL.M\n", False], [None, False],
               [5, False]],
    "sample_name": [["40329", True], ["Blank", True], ["AF26", True], ["A b.c-d_e", True],
                    ["x" * 40, True], ["x" * 41, False], [" lead", False], ["trail ", False],
                    ["", False], ['say "hi"', False], ["it's", False], ["a\nb", False],
                    ["a;b", False], [None, False], [12, False]],
    "data_file": [["GC2_R000417", True], ["GC2_R000417_2", True], ["A" * 32, True],
                  ["A" * 33, False], ["GC2 R1", False], ["GC2.R1", False], ["", False],
                  ["..\\x", False], [None, False]],
    "vial": [[1, 100, True], [100, 100, True], [101, 100, False], [0, 100, False],
             [-1, 100, False], [True, 100, False], [2.0, 100, False], ["2", 100, False],
             [None, 100, False], [150, 150, True]],
    "dde_service": [[None, True], ["HPCORE", True], ["HPCORE 1", True], ["a.b_c-d", True],
                    ["x" * 64, True], ["x" * 65, False], ["", False], ["bad|name", False],
                    ['q"', False], [5, False]],
    "instrument_number": [[1, True], [8, True], [0, False], [9, False], [True, False],
                          [1.0, False], ["1", False], [None, False]],
}


def _run(group, case):
    if group == "vial":
        value, tray, ok = case
        return rules.valid_vial(value, tray), ok
    value, ok = case
    return CHECK[group](value), ok


@pytest.mark.parametrize("group", sorted(INLINE))
def test_inline_cases(group):
    for case in INLINE[group]:
        got, ok = _run(group, case)
        assert got is ok, (group, case)


def test_shared_case_file_every_case():
    if not CASES.is_file():
        pytest.skip("lane P's tests/fixtures/chemstation/name_rules.json is not merged yet")
    data = json.loads(CASES.read_text(encoding="utf-8"))
    assert set(data) == set(CHECK) | {"vial"}
    n = 0
    for group, cases in data.items():
        assert cases, group
        for case in cases:
            got, ok = _run(group, case)
            assert got is ok, (group, case)
            n += 1
    assert n >= 30


def test_constants_match_the_master_contract():
    assert rules.TRAY_MAX == 150
    assert list(rules.INSTRUMENT_NUMBER) == list(range(1, 9))
    assert rules.METHOD_RE.pattern == r"[A-Za-z0-9_-]{1,32}\.M"
    assert rules.DATA_FILE_RE.pattern == r"[A-Za-z0-9_-]{1,32}"
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_rules.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'gc_agent.chemstation'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/__init__.py`:

```python
"""The ChemStation bridge (spec §4, §5): reads ChemStation's status over DDE
and starts one vial at a time when the hub says go. Stdlib only; every
Windows-only import is lazy, so this package imports on macOS and Linux."""
```

`agent/gc_agent/chemstation/rules.py`:

```python
"""Name, file and vial rules (spec §4 "Argument rules"): the agent's copy of
the hub's ``cs_rules.py`` (master §3.1). Both are pinned by
``tests/fixtures/chemstation/name_rules.json``. Stdlib only."""
from __future__ import annotations

import re

METHOD_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\.M")
SAMPLE_NAME_RE = re.compile(r"[A-Za-z0-9_.\-](?:[A-Za-z0-9 _.\-]{0,38}[A-Za-z0-9_.\-])?")
DATA_FILE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
DDE_SERVICE_RE = re.compile(r"[A-Za-z0-9 _.-]{1,64}")
INSTRUMENT_NUMBER = range(1, 9)
TRAY_MAX = 150


def _full(rx, v):
    return isinstance(v, str) and rx.fullmatch(v) is not None


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def valid_method(v):
    return _full(METHOD_RE, v)


def valid_sample_name(v):
    return _full(SAMPLE_NAME_RE, v)


def valid_data_file(v):
    return _full(DATA_FILE_RE, v)


def valid_vial(v, tray_size):
    """An int (not a bool) from 1 to *tray_size*."""
    return _int(v) and _int(tray_size) and 1 <= v <= tray_size


def valid_dde_service(v):
    """None is valid: it means "read win.ini"."""
    return v is None or _full(DDE_SERVICE_RE, v)


def valid_instrument_number(v):
    return _int(v) and v in INSTRUMENT_NUMBER
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_rules.py tests/agent/test_agent_compat.py -q`
Expected: PASS (the shared-file test reports a skip until lane P merges).

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/__init__.py agent/gc_agent/chemstation/rules.py tests/agent/test_cs_rules.py
git commit -m "v9 A: chemstation package and rules.py (the agent's cs_rules)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A2: transport.py

**Files:**
- Create: `agent/gc_agent/chemstation/transport.py`
- Test: `tests/agent/test_cs_transport.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_transport.py`:

```python
import pytest

from gc_agent.chemstation import transport as tr


def test_error_hierarchy():
    assert issubclass(tr.DdeTimeout, tr.DdeError)
    assert issubclass(tr.DdeNoServer, tr.DdeError)
    assert tr.TOPICS == ("SYSTEM", "CPWAIT", "CPNOWAIT")


def test_base_transport_is_abstract_and_close_is_safe():
    t = tr.Transport()
    with pytest.raises(NotImplementedError):
        t.request("SYSTEM", "Status")
    with pytest.raises(NotImplementedError):
        t.execute("CPNOWAIT", "x", False, 5)
    t.close()
    t.close()


@pytest.mark.parametrize("topic,wait", [("CPWAIT", True), ("CPNOWAIT", False)])
def test_execute_modes_allowed(topic, wait):
    tr.check_execute(topic, 'LoadMethod _MethPath$, "A.M"', wait, 60)


@pytest.mark.parametrize("topic,wait", [("SYSTEM", True), ("SYSTEM", False), ("CPWAIT", False),
                                        ("CPNOWAIT", True), ("CPWAIT", 1), ("CPNOWAIT", 0),
                                        ("OTHER", False)])
def test_execute_modes_refused(topic, wait):
    with pytest.raises(ValueError):
        tr.check_execute(topic, "x", wait, 5)


@pytest.mark.parametrize("cmd", ["", "a\nb", "a\rb", "a\0b", "x" * 256, None, 5])
def test_execute_command_shape(cmd):
    with pytest.raises(ValueError):
        tr.check_execute("CPNOWAIT", cmd, False, 5)


@pytest.mark.parametrize("timeout", [0, -1, 121, True, "5", None])
def test_execute_timeout_bounds(timeout):
    with pytest.raises(ValueError):
        tr.check_execute("CPNOWAIT", "x", False, timeout)


def test_request_checks():
    tr.check_request("SYSTEM", "Status")
    tr.check_request("CPNOWAIT", "ACQSTATUS$")
    for topic, item in (("NOPE", "x"), ("SYSTEM", ""), ("SYSTEM", None), ("SYSTEM", "x" * 65)):
        with pytest.raises(ValueError):
            tr.check_request(topic, item)
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_transport.py -q`
Expected: FAIL — `ImportError: cannot import name 'transport'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/transport.py`:

```python
"""The Transport interface the bridge talks to (spec §4). The real one is
``dde.DdeTransport`` (Windows); tests use ``tests/fakes/fake_chemstation.py``.

``request(topic, item) -> str`` reads one item; ``execute(topic, command,
wait, timeout_s) -> None`` runs one command: ``(CPWAIT, wait=True)`` returns
when ChemStation finished it, ``(CPNOWAIT, wait=False)`` when it was queued.
Only ``ops._send`` calls ``execute``."""
from __future__ import annotations

TOPIC_SYSTEM = "SYSTEM"
TOPIC_CPWAIT = "CPWAIT"
TOPIC_CPNOWAIT = "CPNOWAIT"
TOPICS = (TOPIC_SYSTEM, TOPIC_CPWAIT, TOPIC_CPNOWAIT)
EXECUTE_MODES = ((TOPIC_CPWAIT, True), (TOPIC_CPNOWAIT, False))
MAX_COMMAND = 255
MAX_TIMEOUT_S = 120


class DdeError(Exception):
    """A DDE call failed: the conversation broke or the server refused it."""


class DdeTimeout(DdeError):
    """A DDE transaction did not finish within its timeout."""


class DdeNoServer(DdeError):
    """No DDE server answered for this service and topic (ChemStation closed)."""


def check_request(topic, item):
    if topic not in TOPICS:
        raise ValueError("unknown DDE topic %r" % (topic,))
    if not isinstance(item, str) or not item or len(item) > 64:
        raise ValueError("bad DDE item %r" % (item,))


def check_execute(topic, command, wait, timeout_s):
    if not isinstance(wait, bool) or (topic, wait) not in EXECUTE_MODES:
        raise ValueError("execute needs (CPWAIT, wait=True) or (CPNOWAIT, wait=False), got (%r, %r)"
                         % (topic, wait))
    if (not isinstance(command, str) or not command or len(command) > MAX_COMMAND
            or any(c in command for c in "\r\n\0")):
        raise ValueError("bad command %r" % (command,))
    if (not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool)
            or not 0 < timeout_s <= MAX_TIMEOUT_S):
        raise ValueError("bad timeout %r" % (timeout_s,))


class Transport:
    """One connection to ChemStation's DDE server, used by one thread."""

    def request(self, topic, item):
        raise NotImplementedError

    def execute(self, topic, command, wait, timeout_s):
        raise NotImplementedError

    def close(self):
        """Release the connection. Safe to call twice."""
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_transport.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/transport.py tests/agent/test_cs_transport.py
git commit -m "v9 A: Transport interface and DDE errors" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A3: The fake ChemStation, reads and the clock

**Files:**
- Create: `tests/fakes/__init__.py` (empty), `tests/fakes/fake_chemstation.py`
- Modify: `tests/agent/conftest.py`
- Test: `tests/agent/test_cs_fake.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_fake.py`:

```python
"""The fake ChemStation itself (spec §19): reads, the virtual clock, closed."""
import pytest

from gc_agent.chemstation.transport import DdeError, DdeNoServer, DdeTimeout


def test_reads_every_status_variable(cs):
    assert cs.request("CPNOWAIT", "ACQSTATUS$") == "STANDBY"
    assert cs.request("CPNOWAIT", "_MethodOn") == "0"
    assert cs.request("CPNOWAIT", "_SequenceOn") == "0"
    assert cs.request("CPNOWAIT", "_MethFile$") == "DIESEL.M"
    assert cs.request("CPNOWAIT", "_InstName$") == "GC2"
    for item in ("_MethPath$", "_DataPath$", "_DataFile$", "_SAMPLE$"):
        assert isinstance(cs.request("CPNOWAIT", item), str)
    assert cs.request("SYSTEM", "Status") == "READY"
    assert "CPWAIT" in cs.request("SYSTEM", "Topics")
    assert len(cs.requests) == 11


def test_unknown_items_are_dde_errors(cs):
    with pytest.raises(DdeError):
        cs.request("CPNOWAIT", "_Secret$")
    with pytest.raises(DdeError):
        cs.request("SYSTEM", "Nope")


def test_cp_busy_follows_the_clock(cs, clock):
    cs.set_cp_busy(30)
    assert cs.request("SYSTEM", "Status") == "BUSY"
    clock.advance(31)
    assert cs.request("SYSTEM", "Status") == "READY"


def test_closed_chemstation_is_no_server_and_nothing_is_recorded(cs):
    cs.quit()
    with pytest.raises(DdeNoServer):
        cs.request("SYSTEM", "Status")
    with pytest.raises(DdeNoServer):
        cs.execute("CPNOWAIT", '_SAMPLE$ = "x"', False, 10)
    assert cs.executed == [] and cs.requests == []
    cs.launch()
    assert cs.request("SYSTEM", "Status") == "READY"


@pytest.mark.parametrize("fault,exc", [("error", DdeError), ("timeout", DdeTimeout)])
def test_dde_faults(cs, fault, exc):
    cs.dde_fault = fault
    with pytest.raises(exc):
        cs.request("CPNOWAIT", "ACQSTATUS$")


def test_forced_status_wins(cs):
    cs.force = ("NOTREADY", 0)
    assert cs.request("CPNOWAIT", "ACQSTATUS$") == "NOTREADY"
    cs.force = None
    assert cs.request("CPNOWAIT", "ACQSTATUS$") == "STANDBY"


def test_close_is_counted_and_harmless(cs):
    cs.close()
    cs.close()
    assert cs.closes == 2
    assert cs.request("SYSTEM", "Status") == "READY"
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_fake.py -q`
Expected: FAIL — `fixture 'cs' not found`.

- [ ] **Step 3: Implement** — append to `tests/agent/conftest.py` (after the `clock` fixture):

```python
TESTS = REPO / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))


@pytest.fixture
def cs(clock):
    """A fake ChemStation on the test's clock (vial variable and abort command
    are test stand-ins; ops refuses them until phase0_done)."""
    from fakes.fake_chemstation import FakeChemStation
    return FakeChemStation(clock)


@pytest.fixture
def phase0_done(monkeypatch):
    """Pretend phase 0 confirmed the vial variable and the abort command."""
    from gc_agent.chemstation import ops
    monkeypatch.setattr(ops, "VIAL_VARIABLE", "TESTVIAL")
    monkeypatch.setattr(ops, "ABORT_COMMAND", "TESTABORT")
```

Create `tests/fakes/__init__.py` empty. Create `tests/fakes/fake_chemstation.py`:

```python
"""An in-memory ChemStation behind the Transport interface (spec §19).

Time is virtual: the fake reads ``clock()`` on every call and moves a run
through PRERUN -> INJECTING -> RUN -> POSTRUN -> cooldown NOTREADY -> STANDBY
by the elapsed time (``Timing``). It accepts only the command strings ops.py
may send and raises ``FakeRejected`` for anything else, so a test proves
nothing else reached ChemStation. ``executed`` records every execute.

Scripted behaviours: ``fault`` for the next RunMethod ("error",
"stuck-prerun", "no-injection", "no-start"); ``start_external_run()`` (a run
started at the PC); ``quit()``/``launch()`` (ChemStation closed ->
DdeNoServer); ``set_cp_busy(seconds)``; ``dde_fault`` ("error" | "timeout")
for every call; ``force`` = (ACQSTATUS$, _MethodOn) to pin the status.
Python 3.9, stdlib only (it runs in the agent CI)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

_AGENT = Path(__file__).resolve().parents[2] / "agent"
if str(_AGENT) not in sys.path:
    sys.path.insert(0, str(_AGENT))

from gc_agent.chemstation.transport import (  # noqa: E402
    TOPIC_CPNOWAIT, TOPIC_CPWAIT, TOPIC_SYSTEM, DdeError, DdeNoServer, DdeTimeout, Transport,
    check_execute, check_request)

FAULTS = (None, "error", "stuck-prerun", "no-injection", "no-start")


class FakeRejected(AssertionError):
    """ChemStation was sent a command ops.py may never send."""


class Timing:
    def __init__(self, prerun=30.0, injecting=10.0, run=600.0, postrun=20.0, cooldown=120.0):
        self.prerun = prerun
        self.injecting = injecting
        self.run = run
        self.postrun = postrun
        self.cooldown = cooldown

    @property
    def total(self):
        return self.prerun + self.injecting + self.run + self.postrun


class FakeChemStation(Transport):
    def __init__(self, clock, *, inst_name="GC2", method="DIESEL.M",
                 meth_path="C:\\Chem32\\1\\METHODS", data_path="C:\\Chem32\\1\\DATA",
                 timing=None, vial_variable="TESTVIAL", abort_command="TESTABORT"):
        self.clock = clock
        self.timing = timing or Timing()
        self.inst_name = inst_name
        self.method = method
        self.meth_path = meth_path
        self.data_path = data_path
        self.data_file = ""
        self.sample = ""
        self.vial = None
        self.vial_variable = vial_variable
        self.abort_command = abort_command
        self.methods = {"DIESEL.M", "GASOLINE.M"}
        self.load_seconds = 5.0
        self.sequence_on = 0
        self.running = True          # ChemStation is open
        self.dde_fault = None        # None | "error" | "timeout": every call fails
        self.fault = None            # applies to the next RunMethod (FAULTS)
        self.force = None            # (ACQSTATUS$, _MethodOn) that wins over the run
        self.executed = []           # (topic, command, wait, timeout_s), rejected ones too
        self.requests = []           # (topic, item)
        self.runs = []               # every run started (RunMethod or at the PC)
        self.closes = 0
        self._run = None
        self._cool_until = None
        self._busy_until = None

    # ── scripting ─────────────────────────────────────────────────────────
    def quit(self):
        self.running = False

    def launch(self):
        self.running = True

    def set_cp_busy(self, seconds):
        self._busy_until = self.clock() + seconds

    def executed_commands(self):
        return [c for _t, c, _w, _s in self.executed]

    # ── Transport ─────────────────────────────────────────────────────────
    def close(self):
        self.closes += 1

    def request(self, topic, item):
        check_request(topic, item)
        self._gate()
        self.requests.append((topic, item))
        if topic == TOPIC_SYSTEM:
            if item == "Status":
                return "BUSY" if self._cp_busy() else "READY"
            if item == "Topics":
                return "SYSTEM\tCPWAIT\tCPNOWAIT"
            if item == "SysItems":
                return "Topics\tSysItems\tStatus"
            raise DdeError("SYSTEM has no item %s" % item)
        values = self.values()
        if item not in values:
            raise DdeError("ChemStation has no variable %s" % item)
        return values[item]

    # >>> execute (Task A4 replaces this block)
    def execute(self, topic, command, wait, timeout_s):
        check_execute(topic, command, wait, timeout_s)
        self._gate()
        self.executed.append((topic, command, wait, timeout_s))
        raise FakeRejected("ChemStation was sent a command ops.py may not send: %r" % (command,))
    # <<< execute

    # ── state ─────────────────────────────────────────────────────────────
    def values(self):
        acq, method_on = self.acq()
        return {"ACQSTATUS$": acq, "_MethodOn": str(method_on),
                "_SequenceOn": str(self.sequence_on), "_MethPath$": self.meth_path,
                "_MethFile$": self.method, "_DataPath$": self.data_path,
                "_DataFile$": self.data_file, "_SAMPLE$": self.sample,
                "_InstName$": self.inst_name}

    def acq(self):
        """(ACQSTATUS$, _MethodOn) now."""
        self._tick()
        if self.force is not None:
            return self.force
        now = self.clock()
        r = self._run
        if r is not None:
            T = r["timing"]
            t = now - r["t0"]
            if r["fault"] == "stuck-prerun" or t < T.prerun:
                return "PRERUN", 1
            if t < T.prerun + T.injecting:
                return "INJECTING", 1
            if r["fault"] == "error":
                return "ERROR", 0
            if t < T.prerun + T.injecting + T.run:
                return "RUN", 1
            return "POSTRUN", 1
        if self._cool_until is not None and now < self._cool_until:
            return "NOTREADY", 0
        return "STANDBY", 0

    def _tick(self):
        r = self._run
        if r is None:
            return
        T = r["timing"]
        t = self.clock() - r["t0"]
        if r["fault"] in ("stuck-prerun", "error"):
            return
        if r["fault"] == "no-injection":
            if t >= T.prerun:
                self._finish(r, r["t0"] + T.prerun, injected=False)
            return
        if t >= T.prerun + T.injecting:
            self.data_file = r["data_file"]
        if t >= T.total:
            self._finish(r, r["t0"] + T.total, injected=True)

    def _finish(self, r, at, injected):
        r["ended_at"] = at
        r["injected"] = injected
        if injected:
            self.data_file = r["data_file"]
        self._run = None
        self._cool_until = at + (self.timing.cooldown if injected else 0.0)

    def _cp_busy(self):
        return self._busy_until is not None and self.clock() < self._busy_until

    def _gate(self):
        if not self.running:
            raise DdeNoServer("ChemStation is not running")
        if self.dde_fault == "timeout":
            raise DdeTimeout("scripted DDE timeout")
        if self.dde_fault == "error":
            raise DdeError("scripted DDE error")
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_fake.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/fakes/__init__.py tests/fakes/fake_chemstation.py tests/agent/conftest.py tests/agent/test_cs_fake.py
git commit -m "v9 A: fake ChemStation (reads, virtual clock, closed)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A4: The fake ChemStation, commands, run timing and faults

**Files:**
- Modify: `tests/fakes/fake_chemstation.py`
- Test: `tests/agent/test_cs_fake.py`

- [ ] **Step 1: Write the failing test** — append to `tests/agent/test_cs_fake.py`:

```python
from fakes.fake_chemstation import FakeRejected  # noqa: E402

LOAD = 'LoadMethod _MethPath$, "GASOLINE.M"'


def _status(cs):
    return cs.request("CPNOWAIT", "ACQSTATUS$"), cs.request("CPNOWAIT", "_MethodOn")


def _start(cs, data_file="GC2_R000417", name="40329", vial=13):
    cs.execute("CPNOWAIT", '_SAMPLE$ = "%s"' % name, False, 10)
    cs.execute("CPNOWAIT", "TESTVIAL = %d" % vial, False, 10)
    cs.execute("CPNOWAIT", 'RunMethod _DataPath$,, "%s"' % data_file, False, 10)


def test_load_method_waits_and_changes_the_method(cs, clock):
    t0 = clock()
    cs.execute("CPWAIT", LOAD, True, 60)
    assert cs.method == "GASOLINE.M" and clock() - t0 == cs.load_seconds
    assert cs.executed == [("CPWAIT", LOAD, True, 60)]


def test_load_method_rules(cs, clock):
    with pytest.raises(DdeError):
        cs.execute("CPWAIT", 'LoadMethod _MethPath$, "NOPE.M"', True, 60)
    with pytest.raises(FakeRejected):
        cs.execute("CPNOWAIT", LOAD, False, 10)
    cs.load_seconds = 90
    with pytest.raises(DdeTimeout):
        cs.execute("CPWAIT", LOAD, True, 60)


def test_a_normal_run_and_its_cooldown(cs, clock):
    _start(cs)
    assert (cs.sample, cs.vial) == ("40329", 13)
    T = cs.timing
    seen = []
    for dt in (1, T.prerun, T.injecting, T.run, T.postrun, 1, T.cooldown):
        clock.advance(dt)
        seen.append(_status(cs))
    assert seen == [("PRERUN", "1"), ("INJECTING", "1"), ("RUN", "1"), ("POSTRUN", "1"),
                    ("NOTREADY", "0"), ("NOTREADY", "0"), ("STANDBY", "0")]
    assert cs.request("CPNOWAIT", "_DataFile$") == "GC2_R000417"
    assert cs.runs[0]["injected"] is True and cs.runs[0]["external"] is False


def test_run_method_while_running_is_refused(cs, clock):
    _start(cs)
    with pytest.raises(DdeError):
        cs.execute("CPNOWAIT", 'RunMethod _DataPath$,, "GC2_R000418"', False, 10)


@pytest.mark.parametrize("cmd", ['Print "hello"', "RunMacro \"x.mac\"",
                                 'RunMethod _DataPath$,, "A"; LoadMethod', "TESTVIAL = 1000",
                                 "OTHERVAR = 3", '_SAMPLE$ = "a"b"', "Abort"])
def test_anything_else_is_rejected_and_recorded(cs, cmd):
    with pytest.raises(FakeRejected):
        cs.execute("CPNOWAIT", cmd, False, 10)
    assert cs.executed_commands() == [cmd]


def test_vial_variable_unknown_to_this_fake_is_rejected(cs):
    cs.vial_variable = None
    with pytest.raises(FakeRejected):
        cs.execute("CPNOWAIT", "TESTVIAL = 3", False, 10)


def test_abort_ends_the_run(cs, clock):
    _start(cs)
    clock.advance(cs.timing.prerun + cs.timing.injecting + 5)
    assert _status(cs) == ("RUN", "1")
    cs.execute("CPNOWAIT", "TESTABORT", False, 10)
    assert _status(cs) == ("STANDBY", "0")
    assert cs.runs[0]["aborted"] is True


def test_fault_error(cs, clock):
    cs.fault = "error"
    _start(cs)
    clock.advance(cs.timing.prerun + cs.timing.injecting + 1)
    assert _status(cs) == ("ERROR", "0")
    cs.clear_error()
    assert _status(cs) == ("STANDBY", "0")


def test_fault_stuck_prerun(cs, clock):
    cs.fault = "stuck-prerun"
    _start(cs)
    clock.advance(3600)
    assert _status(cs) == ("PRERUN", "1")


def test_fault_no_injection(cs, clock):
    cs.fault = "no-injection"
    _start(cs)
    clock.advance(cs.timing.prerun + 1)
    assert _status(cs) == ("STANDBY", "0")
    assert cs.request("CPNOWAIT", "_DataFile$") == ""
    assert cs.runs[0]["injected"] is False


def test_fault_no_start(cs, clock):
    cs.fault = "no-start"
    _start(cs)
    clock.advance(120)
    assert _status(cs) == ("STANDBY", "0")
    assert cs.runs[0]["started"] is False


def test_fault_applies_to_one_run_only(cs, clock):
    cs.fault = "no-start"
    _start(cs)
    _start(cs, data_file="GC2_R000418")
    clock.advance(1)
    assert _status(cs) == ("PRERUN", "1")


def test_external_run(cs, clock):
    cs.start_external_run("MANUAL01", "walk-in")
    clock.advance(1)
    assert _status(cs) == ("PRERUN", "1")
    assert cs.runs[0]["external"] is True and cs.executed == []
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_fake.py -q`
Expected: FAIL — `FakeRejected` raised for the LoadMethod and RunMethod commands.

- [ ] **Step 3: Implement** — in `tests/fakes/fake_chemstation.py`, after the `FAULTS` line add:

```python
LOAD_RE = re.compile(r'LoadMethod _MethPath\$, "([A-Za-z0-9_-]{1,32}\.M)"')
SAMPLE_RE = re.compile(r'_SAMPLE\$ = "([A-Za-z0-9 _.\-]{1,40})"')
RUN_RE = re.compile(r'RunMethod _DataPath\$,, "([A-Za-z0-9_-]{1,32})"')
```

and replace everything from `# >>> execute (Task A4 replaces this block)` to `# <<< execute` (inclusive) with:

```python
    def execute(self, topic, command, wait, timeout_s):
        check_execute(topic, command, wait, timeout_s)
        self._gate()
        self.executed.append((topic, command, wait, timeout_s))
        self._tick()
        m = LOAD_RE.fullmatch(command)
        if m:
            if topic != TOPIC_CPWAIT:
                raise FakeRejected("LoadMethod must be sent with CPWAIT: %r" % (command,))
            return self._load(m.group(1), timeout_s)
        if topic != TOPIC_CPNOWAIT:
            raise FakeRejected("only LoadMethod is sent with CPWAIT: %r" % (command,))
        m = SAMPLE_RE.fullmatch(command)
        if m:
            self.sample = m.group(1)
            return None
        if self.vial_variable:
            m = re.fullmatch(re.escape(self.vial_variable) + r" = ([0-9]{1,3})", command)
            if m and 1 <= int(m.group(1)) <= 150:
                self.vial = int(m.group(1))
                return None
        m = RUN_RE.fullmatch(command)
        if m:
            return self._run_method(m.group(1))
        if self.abort_command is not None and command == self.abort_command:
            return self._abort()
        raise FakeRejected("ChemStation was sent a command ops.py may not send: %r" % (command,))

    def start_external_run(self, data_file, sample):
        """A run started by a person at the PC (not over DDE)."""
        self.sample = sample
        self._start_run(data_file, external=True)

    def clear_error(self):
        if self._run is not None:
            self._run["ended_at"] = self.clock()
            self._run["injected"] = False
        self._run = None

    def _load(self, method, timeout_s):
        if method not in self.methods:
            raise DdeError("LoadMethod: %s not found" % method)
        if self.acq()[1] == 1:
            raise DdeError("LoadMethod: a run is in progress")
        if self.load_seconds > timeout_s:
            self.clock.advance(timeout_s)
            raise DdeTimeout("LoadMethod did not finish within %s s" % timeout_s)
        self.clock.advance(self.load_seconds)
        self.method = method
        return None

    def _run_method(self, data_file):
        acq, method_on = self.acq()
        if method_on == 1 or acq != "STANDBY":
            raise DdeError("RunMethod refused: ChemStation is %s" % acq)
        fault, self.fault = self.fault, None
        if fault == "no-start":
            self.runs.append({"data_file": data_file, "sample": self.sample, "vial": self.vial,
                              "method": self.method, "external": False, "started": False,
                              "aborted": False, "injected": False})
            return None
        self._start_run(data_file, external=False, fault=fault)
        return None

    def _start_run(self, data_file, external, fault=None):
        r = {"t0": self.clock(), "timing": self.timing, "fault": fault, "data_file": data_file,
             "sample": self.sample, "vial": self.vial, "method": self.method,
             "external": external, "started": True, "aborted": False, "injected": None}
        self.runs.append(r)
        self._run = r
        self._cool_until = None

    def _abort(self):
        r = self._run
        if r is not None:
            r["aborted"] = True
            r["ended_at"] = self.clock()
            r["injected"] = False
        self._run = None
        self._cool_until = None
        return None
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_fake.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/fakes/fake_chemstation.py tests/agent/test_cs_fake.py
git commit -m "v9 A: fake ChemStation commands, run timing and scripted faults" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A5: dde.py, DDEML over ctypes

**Files:**
- Create: `agent/gc_agent/chemstation/dde.py`
- Test: `tests/agent/test_cs_dde.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_dde.py`:

```python
"""dde.py imports anywhere (Windows-only ctypes is lazy); on Windows a
DdeTransport with no server fails cleanly with DdeNoServer."""
import os
import sys
import threading

import pytest

from gc_agent.chemstation import dde
from gc_agent.chemstation.transport import DdeError, DdeNoServer, Transport


def test_imports_anywhere_and_is_a_transport():
    assert issubclass(dde.DdeTransport, Transport)
    assert dde.XTYP_REQUEST == 0x20B0 and dde.XTYP_EXECUTE == 0x4050
    assert dde.CF_TEXT == 1 and dde.EXECUTE_ENCODING == "cp1252"
    assert dde.errname(0x400A) == "DMLERR_NO_CONV_ESTABLISHED (0x400a)"


@pytest.mark.skipif(sys.platform == "win32", reason="the non-Windows behaviour")
def test_off_windows_a_transport_is_a_dde_error():
    with pytest.raises(DdeError):
        dde.DdeTransport("HPCORE")


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows DDEML")
def test_no_server_is_a_clean_dde_no_server():
    t = dde.DdeTransport("GCHUB_NO_SUCH_SERVICE_%d" % os.getpid())
    try:
        with pytest.raises(DdeNoServer):
            t.request("SYSTEM", "Status")
        with pytest.raises(DdeNoServer):
            t.execute("CPNOWAIT", '_SAMPLE$ = "x"', False, 2)
    finally:
        t.close()
    t.close()
    with pytest.raises(DdeError):
        t.request("SYSTEM", "Status")


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows DDEML")
def test_another_thread_is_refused():
    t = dde.DdeTransport("GCHUB_NO_SUCH_SERVICE_%d" % os.getpid())
    errors = []

    def other():
        try:
            t.request("SYSTEM", "Status")
        except DdeError as exc:
            errors.append(exc)

    th = threading.Thread(target=other)
    th.start()
    th.join()
    t.close()
    assert errors and "thread" in str(errors[0])
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_dde.py -q`
Expected: FAIL — `ImportError: cannot import name 'dde'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/dde.py`:

```python
"""DDEML client over ctypes (spec §4): one DDE instance, one conversation
per topic (SYSTEM, CPWAIT, CPNOWAIT), CF_TEXT, decoded cp1252.

Windows only: user32 is bound inside ``_load_api()``, which runs when a
DdeTransport is created, so this module imports anywhere. DDEML ties an
instance to the thread that created it: every call must come from that
thread (the bridge thread), and the transport checks it. Pending window
messages for DDEML's hidden windows are dispatched before each transaction
(a server's terminate, a late ack), since the bridge thread has no message
loop of its own.

Phase 0 (verify on GC-2): commands are sent as cp1252 bytes plus NUL on a
Unicode instance; if ChemStation ignores them, set EXECUTE_ENCODING to
"utf-16-le" in a v9.0.x patch."""
from __future__ import annotations

import logging
import sys
import threading

from .transport import DdeError, DdeNoServer, DdeTimeout, Transport, check_execute, check_request

log = logging.getLogger("gc_agent.chemstation.dde")

CF_TEXT = 1
CP_WINUNICODE = 1200
APPCMD_CLIENTONLY = 0x00000010
CBF_SKIP_ALLNOTIFICATIONS = 0x003C0000
XCLASS_DATA = 0x2000
XCLASS_FLAGS = 0x4000
XTYP_REQUEST = 0x00B0 | XCLASS_DATA
XTYP_EXECUTE = 0x0050 | XCLASS_FLAGS
PM_REMOVE = 0x0001
DMLERR_NO_ERROR = 0
DMLERR_NO_CONV_ESTABLISHED = 0x400A
DMLERR_SERVER_DIED = 0x400E
DMLERR_TIMEOUTS = (0x4000, 0x4002, 0x4005, 0x400B, 0x4010)
DMLERR_NAMES = {
    0x4000: "ADVACKTIMEOUT", 0x4001: "BUSY", 0x4002: "DATAACKTIMEOUT",
    0x4003: "DLL_NOT_INITIALIZED", 0x4004: "DLL_USAGE", 0x4005: "EXECACKTIMEOUT",
    0x4006: "INVALIDPARAMETER", 0x4007: "LOW_MEMORY", 0x4008: "MEMORY_ERROR",
    0x4009: "NOTPROCESSED", 0x400A: "NO_CONV_ESTABLISHED", 0x400B: "POKEACKTIMEOUT",
    0x400C: "POSTMSG_FAILED", 0x400D: "REENTRANCY", 0x400E: "SERVER_DIED",
    0x400F: "SYS_ERROR", 0x4010: "UNADVACKTIMEOUT", 0x4011: "UNFOUND_QUEUE_ID",
}
EXECUTE_ENCODING = "cp1252"
REQUEST_TIMEOUT_MS = 5000
MAX_DATA = 64 * 1024

_api = None
_api_lock = threading.Lock()


def errname(code):
    return "DMLERR_%s (0x%04x)" % (DMLERR_NAMES.get(code, "UNKNOWN"), code)


def _load_api():
    """Bind user32's DDEML functions once. Raises DdeError off Windows."""
    global _api
    with _api_lock:
        if _api is not None:
            return _api
        if sys.platform != "win32":
            raise DdeError("DDE needs Windows")
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        HSZ = ctypes.c_void_p
        HCONV = ctypes.c_void_p
        HDDEDATA = ctypes.c_void_p
        CALLBACK = ctypes.WINFUNCTYPE(HDDEDATA, wintypes.UINT, wintypes.UINT, HCONV, HSZ, HSZ,
                                      HDDEDATA, ctypes.c_size_t, ctypes.c_size_t)
        u.DdeInitializeW.argtypes = [ctypes.POINTER(wintypes.DWORD), CALLBACK, wintypes.DWORD,
                                     wintypes.DWORD]
        u.DdeInitializeW.restype = wintypes.UINT
        u.DdeCreateStringHandleW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int]
        u.DdeCreateStringHandleW.restype = HSZ
        u.DdeFreeStringHandle.argtypes = [wintypes.DWORD, HSZ]
        u.DdeFreeStringHandle.restype = wintypes.BOOL
        u.DdeConnect.argtypes = [wintypes.DWORD, HSZ, HSZ, ctypes.c_void_p]
        u.DdeConnect.restype = HCONV
        u.DdeClientTransaction.argtypes = [ctypes.c_void_p, wintypes.DWORD, HCONV, HSZ,
                                           wintypes.UINT, wintypes.UINT, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD)]
        u.DdeClientTransaction.restype = HDDEDATA
        u.DdeGetData.argtypes = [HDDEDATA, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        u.DdeGetData.restype = wintypes.DWORD
        u.DdeFreeDataHandle.argtypes = [HDDEDATA]
        u.DdeFreeDataHandle.restype = wintypes.BOOL
        u.DdeDisconnect.argtypes = [HCONV]
        u.DdeDisconnect.restype = wintypes.BOOL
        u.DdeUninitialize.argtypes = [wintypes.DWORD]
        u.DdeUninitialize.restype = wintypes.BOOL
        u.DdeGetLastError.argtypes = [wintypes.DWORD]
        u.DdeGetLastError.restype = wintypes.UINT
        u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                   wintypes.UINT, wintypes.UINT]
        u.PeekMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        _api = (ctypes, wintypes, u, CALLBACK)
        return _api


class DdeTransport(Transport):
    def __init__(self, service, request_timeout_ms=REQUEST_TIMEOUT_MS):
        if not isinstance(service, str) or not service:
            raise ValueError("bad DDE service %r" % (service,))
        self.service = service
        self.request_timeout_ms = request_timeout_ms
        self._closed = False
        self._thread = threading.get_ident()
        self._ctypes, self._wt, self._u, callback_type = _load_api()
        self._callback = callback_type(lambda *_args: 0)   # kept alive with the instance
        self._inst = self._wt.DWORD(0)
        rc = self._u.DdeInitializeW(self._ctypes.byref(self._inst), self._callback,
                                    APPCMD_CLIENTONLY | CBF_SKIP_ALLNOTIFICATIONS, 0)
        if rc != DMLERR_NO_ERROR:
            raise DdeError("DdeInitializeW failed: %s" % errname(rc))
        self._hsz = {}
        self._convs = {}

    # ── helpers ───────────────────────────────────────────────────────────
    def _own_thread(self):
        if self._closed:
            raise DdeError("the DDE transport is closed")
        if threading.get_ident() != self._thread:
            raise DdeError("a DDE instance belongs to the thread that created it")

    def _pump(self):
        msg = self._wt.MSG()
        for _ in range(1000):
            if not self._u.PeekMessageW(self._ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                return
            self._u.TranslateMessage(self._ctypes.byref(msg))
            self._u.DispatchMessageW(self._ctypes.byref(msg))

    def _last(self):
        return self._u.DdeGetLastError(self._inst.value)

    def _string(self, s):
        h = self._hsz.get(s)
        if h is None:
            h = self._u.DdeCreateStringHandleW(self._inst.value, s, CP_WINUNICODE)
            if not h:
                raise DdeError("DdeCreateStringHandleW(%r) failed: %s" % (s, errname(self._last())))
            self._hsz[s] = h
        return h

    def _conv(self, topic):
        c = self._convs.get(topic)
        if c:
            return c
        c = self._u.DdeConnect(self._inst.value, self._string(self.service), self._string(topic),
                               None)
        if not c:
            code = self._last()
            if code in (DMLERR_NO_CONV_ESTABLISHED, DMLERR_SERVER_DIED):
                raise DdeNoServer("no DDE server %r for topic %s (is ChemStation running?)"
                                  % (self.service, topic))
            raise DdeError("DdeConnect(%r, %s) failed: %s" % (self.service, topic, errname(code)))
        self._convs[topic] = c
        return c

    def _drop(self, topic):
        c = self._convs.pop(topic, None)
        if c:
            self._u.DdeDisconnect(c)

    def _fail(self, topic, what):
        code = self._last()
        self._drop(topic)
        if code in DMLERR_TIMEOUTS:
            return DdeTimeout("%s timed out: %s" % (what, errname(code)))
        if code in (DMLERR_NO_CONV_ESTABLISHED, DMLERR_SERVER_DIED):
            return DdeNoServer("%s: ChemStation stopped answering (%s)" % (what, errname(code)))
        return DdeError("%s failed: %s" % (what, errname(code)))

    # ── Transport ─────────────────────────────────────────────────────────
    def request(self, topic, item):
        check_request(topic, item)
        self._own_thread()
        self._pump()
        conv = self._conv(topic)
        result = self._wt.DWORD(0)
        h = self._u.DdeClientTransaction(None, 0, conv, self._string(item), CF_TEXT, XTYP_REQUEST,
                                         self.request_timeout_ms, self._ctypes.byref(result))
        if not h:
            raise self._fail(topic, "DDE request %s %s" % (topic, item))
        try:
            n = min(self._u.DdeGetData(h, None, 0, 0), MAX_DATA)
            if n <= 0:
                return ""
            buf = self._ctypes.create_string_buffer(n)
            got = self._u.DdeGetData(h, buf, n, 0)
            raw = buf.raw[:got]
        finally:
            self._u.DdeFreeDataHandle(h)
        return raw.split(b"\0", 1)[0].decode("cp1252", "replace").strip()

    def execute(self, topic, command, wait, timeout_s):
        check_execute(topic, command, wait, timeout_s)
        self._own_thread()
        self._pump()
        conv = self._conv(topic)
        nul = b"\0\0" if EXECUTE_ENCODING.startswith("utf-16") else b"\0"
        data = command.encode(EXECUTE_ENCODING) + nul
        buf = self._ctypes.create_string_buffer(data, len(data))
        result = self._wt.DWORD(0)
        h = self._u.DdeClientTransaction(buf, len(data), conv, None, CF_TEXT, XTYP_EXECUTE,
                                         int(timeout_s * 1000), self._ctypes.byref(result))
        if not h:
            raise self._fail(topic, "DDE execute on %s" % topic)

    def close(self):
        if self._closed:
            return
        if threading.get_ident() != self._thread:
            log.warning("DDE transport closed from another thread; left to the process exit")
            self._closed = True
            return
        for topic in list(self._convs):
            self._drop(topic)
        for h in self._hsz.values():
            self._u.DdeFreeStringHandle(self._inst.value, h)
        self._hsz.clear()
        self._u.DdeUninitialize(self._inst.value)
        self._closed = True
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_dde.py tests/agent/test_agent_compat.py -q -rs`
Expected: PASS on macOS/Linux (the two Windows tests reported as skipped); on the Windows CI leg the two Windows tests pass and the POSIX one is skipped.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/dde.py tests/agent/test_cs_dde.py
git commit -m "v9 A: dde.py, a DDEML client over ctypes (lazy, one thread)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A6: poller.read_status, the state predicates and the method list

**Files:**
- Create: `agent/gc_agent/chemstation/poller.py`, `tests/agent/cs_kit.py`
- Test: `tests/agent/test_cs_poller.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/cs_kit.py` (shared builders; later tasks append to it):

```python
"""Shared builders for the ChemStation tests (not a test module)."""
from __future__ import annotations


def status(acq="STANDBY", mon=0, seq=0, cp="READY", method="DIESEL.M", data_file="",
           inst="GC2", meth_path=None, data_path=None, sample=None):
    """A status dict as poller.read_status returns it."""
    return {"cp_status": cp, "acq_status": acq, "method_on": mon, "sequence_on": seq,
            "meth_path": meth_path, "method": method, "data_path": data_path,
            "data_file": data_file, "sample": sample, "inst_name": inst}
```

`tests/agent/test_cs_poller.py`:

```python
import pytest

from cs_kit import status
from gc_agent.chemstation import poller
from gc_agent.chemstation.transport import Transport


class Canned(Transport):
    def __init__(self, values):
        self.values = values
        self.executed = []

    def request(self, topic, item):
        return self.values[(topic, item)]

    def execute(self, *a):
        self.executed.append(a)


def test_read_status_from_the_fake(cs):
    st = poller.read_status(cs)
    assert st == {"cp_status": "READY", "acq_status": "STANDBY", "method_on": 0,
                  "sequence_on": 0, "meth_path": "C:\\Chem32\\1\\METHODS",
                  "method": "DIESEL.M", "data_path": "C:\\Chem32\\1\\DATA",
                  "data_file": None, "sample": None, "inst_name": "GC2"}
    assert cs.executed == []
    assert {item for _t, item in cs.requests} == {"Status"} | {i for _k, i in poller.STATUS_ITEMS}


def test_read_status_parsing():
    vals = {("SYSTEM", "Status"): " busy\r\n", ("CPNOWAIT", "ACQSTATUS$"): "run\0",
            ("CPNOWAIT", "_MethodOn"): "1.000000", ("CPNOWAIT", "_SequenceOn"): "x",
            ("CPNOWAIT", "_MethPath$"): "C:\\M", ("CPNOWAIT", "_MethFile$"): "A.M",
            ("CPNOWAIT", "_DataPath$"): "", ("CPNOWAIT", "_DataFile$"): "D" * 300,
            ("CPNOWAIT", "_SAMPLE$"): " 40329 ", ("CPNOWAIT", "_InstName$"): "GC2"}
    t = Canned(vals)
    st = poller.read_status(t)
    assert st["cp_status"] == "BUSY" and st["acq_status"] == "RUN"
    assert st["method_on"] == 1 and st["sequence_on"] is None
    assert st["data_path"] is None and len(st["data_file"]) == 200 and st["sample"] == "40329"
    assert t.executed == []


@pytest.mark.parametrize("raw,want", [("0", 0), ("1", 1), ("0.0", 0), ("2", None), ("", None),
                                      ("nan", None), ("yes", None)])
def test_flag(raw, want):
    assert poller._flag(raw) == want


@pytest.mark.parametrize("st,running,idle,notready", [
    (status("STANDBY"), False, True, False),
    (status("NOTREADY"), False, True, True),
    (status("PRERUN", 0), False, False, True),
    (status("PRERUN", 1), True, False, False),
    (status("INJECTING", 1), True, False, False),
    (status("RUN", 1), True, False, False),
    (status("POSTRUN", 1), True, False, False),
    (status("POSTRUN", 0), False, False, False),
    (status("ERROR", 0), False, False, False),
    (status("STANDBY", 1), False, False, False),
])
def test_predicates(st, running, idle, notready):
    assert poller.is_running(st) is running
    assert poller.is_idle(st) is idle
    assert poller.not_ready(st) is notready


def test_list_methods(tmp_path):
    for name in ("DIESEL.M", "gas.m", "BAD NAME.M", "NOTAMETHOD", "X" * 40 + ".M"):
        (tmp_path / name).mkdir()
    (tmp_path / "FILE.M").write_text("not a folder")
    assert poller.list_methods(str(tmp_path)) == ["DIESEL.M", "gas.M"]
    assert poller.list_methods(str(tmp_path / "missing")) is None
    assert poller.list_methods(None) is None


def test_list_methods_caps_at_500(tmp_path):
    for i in range(510):
        (tmp_path / ("M%03d.M" % i)).mkdir()
    assert len(poller.list_methods(str(tmp_path))) == 500


def test_event_shape():
    e = poller.event(5.0, "state", frm="STANDBY", to="PRERUN")
    assert e == {"at": 5.0, "kind": "state", "from": "STANDBY", "to": "PRERUN", "method": None,
                 "data_file": None, "detail": None}
    assert set(poller.PROBLEM_KINDS) < set(poller.EVENT_KINDS)
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_poller.py -q`
Expected: FAIL — `ImportError: cannot import name 'poller'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/poller.py`:

```python
"""Status reads and the events they raise (spec §4 poller, §5 events).

``read_status`` reads the status set over the transport; nothing here ever
executes a command. ``Watcher`` turns successive reads into events. Events
carry ``at`` as clock seconds; the outbox numbers and dates them."""
from __future__ import annotations

import os

from . import rules
from .transport import TOPIC_CPNOWAIT, TOPIC_SYSTEM

STATUS_ITEMS = (
    ("acq_status", "ACQSTATUS$"),
    ("method_on", "_MethodOn"),
    ("sequence_on", "_SequenceOn"),
    ("meth_path", "_MethPath$"),
    ("method", "_MethFile$"),
    ("data_path", "_DataPath$"),
    ("data_file", "_DataFile$"),
    ("sample", "_SAMPLE$"),
    ("inst_name", "_InstName$"),
)
INT_KEYS = ("method_on", "sequence_on")
MAX_TEXT = 200
MAX_METHODS = 500
IDLE_STATES = ("STANDBY", "NOTREADY")
ERROR_STATES = ("ERROR", "BREAK")
EVENT_KINDS = ("state", "pre-run", "post-run", "method-loaded", "cs-closed", "stuck", "error",
               "no-injection", "external-run")
PROBLEM_KINDS = ("stuck", "error", "no-injection", "external-run")


def _text(raw):
    if raw is None:
        return None
    s = str(raw).replace("\0", "").strip()
    return s[:MAX_TEXT] if s else None


def _flag(raw):
    s = _text(raw)
    if s is None:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if v == 0:
        return 0
    if v == 1:
        return 1
    return None


def read_status(t):
    """A fresh read of SYSTEM Status and every STATUS_ITEMS variable.
    DdeError propagates (the caller decides what a failed read means)."""
    cp = _text(t.request(TOPIC_SYSTEM, "Status"))
    st = {"cp_status": cp.upper() if cp else None}
    for key, item in STATUS_ITEMS:
        raw = t.request(TOPIC_CPNOWAIT, item)
        st[key] = _flag(raw) if key in INT_KEYS else _text(raw)
    if st["acq_status"]:
        st["acq_status"] = st["acq_status"].upper()
    return st


def is_running(st):
    """A run is going on: INJECTING or RUN, or PRERUN/POSTRUN with _MethodOn 1."""
    acq = st.get("acq_status")
    return acq in ("INJECTING", "RUN") or (acq in ("PRERUN", "POSTRUN") and st.get("method_on") == 1)


def is_idle(st):
    """No run and no method on: STANDBY or NOTREADY with _MethodOn 0."""
    return st.get("acq_status") in IDLE_STATES and st.get("method_on") == 0


def not_ready(st):
    """Idle but not ready (spec §4 "wait"): NOTREADY, or PRERUN with _MethodOn 0."""
    return st.get("method_on") == 0 and st.get("acq_status") in ("NOTREADY", "PRERUN")


def list_methods(meth_path):
    """The *.M method folders in *meth_path* (sorted, valid names only, at
    most 500; a lower-case ``.m`` is given as ``.M``), or None when the
    folder cannot be read."""
    if not meth_path or not os.path.isdir(meth_path):
        return None
    names = set()
    try:
        with os.scandir(meth_path) as it:
            for e in it:
                try:
                    if not e.is_dir():
                        continue
                except OSError:
                    continue
                n = e.name
                if n[-2:] == ".m":
                    n = n[:-2] + ".M"
                if rules.valid_method(n):
                    names.add(n)
    except OSError:
        return None
    return sorted(names)[:MAX_METHODS]


def event(at, kind, frm=None, to=None, method=None, data_file=None, detail=None):
    return {"at": at, "kind": kind, "from": frm, "to": to, "method": method,
            "data_file": data_file, "detail": detail}
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_poller.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/poller.py tests/agent/cs_kit.py tests/agent/test_cs_poller.py
git commit -m "v9 A: poller.read_status, state predicates, method list" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A7: poller.Watcher, transitions into events

**Files:**
- Modify: `agent/gc_agent/chemstation/poller.py`
- Test: `tests/agent/test_cs_watcher.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_watcher.py`:

```python
from cs_kit import status
from gc_agent.chemstation.poller import Watcher


def kinds(evs):
    return [e["kind"] for e in evs]


def test_first_read_is_not_a_transition(clock):
    w = Watcher(clock)
    assert w.observe(status("NOTREADY")) == []
    assert w.acq_since == clock()


def test_state_change_and_external_run(clock):
    w = Watcher(clock)
    w.observe(status("STANDBY"))
    clock.advance(5)
    evs = w.observe(status("PRERUN", 1, data_file="OLD"))
    assert kinds(evs) == ["state", "external-run"]
    assert evs[0]["from"] == "STANDBY" and evs[0]["to"] == "PRERUN" and evs[0]["at"] == clock()
    assert evs[1]["detail"] == "a run was started at the PC"
    assert w.acq_since == clock()
    clock.advance(40)
    assert kinds(w.observe(status("RUN", 1))) == ["state"]          # raised once per run
    clock.advance(600)
    assert kinds(w.observe(status("NOTREADY", 0))) == ["state"]
    assert kinds(w.observe(status("PRERUN", 1))) == ["state", "external-run"]


def test_the_runners_own_run_is_not_external(clock):
    w = Watcher(clock)
    w.observe(status("STANDBY"))
    assert kinds(w.observe(status("PRERUN", 1), owns_run=True)) == ["state"]
    assert kinds(w.observe(status("RUN", 1), owns_run=True)) == ["state"]


def test_agent_started_during_a_manual_run(clock):
    w = Watcher(clock)
    assert kinds(w.observe(status("RUN", 1))) == ["external-run"]


def test_error_and_break(clock):
    w = Watcher(clock)
    w.observe(status("RUN", 1), owns_run=True)
    evs = w.observe(status("ERROR", 0), owns_run=True)
    assert kinds(evs) == ["state", "error"] and evs[1]["detail"] == "ChemStation is in ERROR"
    assert kinds(w.observe(status("ERROR", 0))) == []
    w2 = Watcher(clock)
    assert kinds(w2.observe(status("BREAK", 0))) == ["error"]


def test_method_loaded_and_cs_closed(clock):
    w = Watcher(clock)
    w.observe(status(method="DIESEL.M"))
    assert kinds(w.observe(status(method="GASOLINE.M"))) == ["method-loaded"]
    assert kinds(w.observe(None)) == ["cs-closed"]
    assert w.observe(None) == []
    assert w.observe(status()) == []                                # reconnect: no transition


def test_hook_log_takes_over_method_and_close(clock):
    w = Watcher(clock)
    w.emit_method_and_close = False
    w.observe(status(method="DIESEL.M"))
    assert w.observe(status(method="GASOLINE.M")) == []
    assert w.observe(None) == []


def test_stuck_idle_not_ready_once(clock):
    w = Watcher(clock)
    w.observe(status("NOTREADY"), stuck_minutes=10)
    clock.advance(599)
    assert w.observe(status("NOTREADY"), stuck_minutes=10) == []
    clock.advance(1)
    evs = w.observe(status("NOTREADY"), stuck_minutes=10)
    assert kinds(evs) == ["stuck"] and evs[0]["detail"] == "idle and not ready (NOTREADY) for 10 min"
    clock.advance(600)
    assert w.observe(status("NOTREADY"), stuck_minutes=10) == []
    w.observe(status("STANDBY"))
    w.observe(status("NOTREADY"), stuck_minutes=10)
    clock.advance(600)
    assert kinds(w.observe(status("NOTREADY"), stuck_minutes=10)) == ["stuck"]


def test_not_ready_while_holding_a_go_is_the_runners_business(clock):
    w = Watcher(clock)
    w.observe(status("NOTREADY"), holds_go=True)
    clock.advance(3600)
    assert w.observe(status("NOTREADY"), holds_go=True) == []


def test_cp_busy_stuck_and_busy_for(clock):
    w = Watcher(clock)
    w.observe(status(cp="BUSY"), stuck_minutes=2)
    clock.advance(61)
    assert w.busy_for() == 61
    w.observe(status(cp="BUSY"), stuck_minutes=2)
    clock.advance(60)
    evs = w.observe(status(cp="BUSY"), stuck_minutes=2)
    assert kinds(evs) == ["stuck"] and "command processor" in evs[0]["detail"]
    w.observe(status(cp="READY"))
    assert w.busy_for() == 0
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_watcher.py -q`
Expected: FAIL — `ImportError: cannot import name 'Watcher'`.

- [ ] **Step 3: Implement** — append to `agent/gc_agent/chemstation/poller.py`:

```python
class Watcher:
    """Successive status reads -> events. ``state`` on every ACQSTATUS$
    change (not on the first read), ``error`` on entering ERROR/BREAK,
    ``external-run`` once per run the runner does not own, ``stuck`` once
    per episode of idle-and-not-ready (unless the runner holds a go) or
    SYSTEM BUSY lasting ``stuck_minutes``, and, unless a hook log supplies
    them (``emit_method_and_close`` False), ``method-loaded`` and
    ``cs-closed``."""

    def __init__(self, clock):
        self.clock = clock
        self.emit_method_and_close = True
        self.last = None
        self.connected = False
        self.acq_since = None
        self.busy_since = None
        self.not_ready_since = None
        self.external = False
        self._raised = set()

    def busy_for(self):
        return self.clock() - self.busy_since if self.busy_since is not None else 0.0

    def observe(self, st, owns_run=False, holds_go=False, stuck_minutes=10):
        now = self.clock()
        ev = []
        if st is None:
            if self.connected and self.emit_method_and_close:
                ev.append(event(now, "cs-closed", detail="ChemStation stopped answering DDE"))
            self.connected = False
            self.last = None
            self.acq_since = self.busy_since = self.not_ready_since = None
            self.external = False
            self._raised.clear()
            return ev
        prev = self.last
        acq = st.get("acq_status")
        before = prev.get("acq_status") if prev is not None else None
        if prev is None or before != acq:
            self.acq_since = now
            if prev is not None:
                ev.append(event(now, "state", frm=before, to=acq, method=st.get("method"),
                                data_file=st.get("data_file")))
            if acq in ERROR_STATES:
                ev.append(event(now, "error", frm=before, to=acq, method=st.get("method"),
                                data_file=st.get("data_file"),
                                detail="ChemStation is in %s" % acq))
        if (prev is not None and self.emit_method_and_close and st.get("method")
                and st.get("method") != prev.get("method")):
            ev.append(event(now, "method-loaded", method=st.get("method")))
        if is_running(st):
            if not self.external and not owns_run:
                ev.append(event(now, "external-run", frm=before, to=acq, method=st.get("method"),
                                data_file=st.get("data_file"),
                                detail="a run was started at the PC"))
                self.external = True
        else:
            self.external = False
        limit = stuck_minutes * 60
        if not_ready(st) and not owns_run and not holds_go:
            if self.not_ready_since is None:
                self.not_ready_since = now
            if now - self.not_ready_since >= limit and "not-ready" not in self._raised:
                ev.append(event(now, "stuck", to=acq, method=st.get("method"),
                                detail="idle and not ready (%s) for %d min" % (acq, stuck_minutes)))
                self._raised.add("not-ready")
        else:
            self.not_ready_since = None
            self._raised.discard("not-ready")
        if st.get("cp_status") == "BUSY":
            if self.busy_since is None:
                self.busy_since = now
            if now - self.busy_since >= limit and "busy" not in self._raised:
                ev.append(event(now, "stuck", to=acq,
                                detail="ChemStation's command processor busy for %d min"
                                % stuck_minutes))
                self._raised.add("busy")
        else:
            self.busy_since = None
            self._raised.discard("busy")
        self.connected = True
        self.last = dict(st)
        return ev
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_watcher.py tests/agent/test_cs_poller.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/poller.py tests/agent/test_cs_watcher.py
git commit -m "v9 A: poller.Watcher turns status reads into events" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A8: probe.py, win.ini and the read-only report

**Files:**
- Create: `agent/gc_agent/chemstation/probe.py`
- Test: `tests/agent/test_cs_probe.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_probe.py`:

```python
import io
import os

from gc_agent.chemstation import probe
from gc_agent.chemstation.transport import DdeError

WIN_INI = ("; junk before any section\n"
           "stray line without a section\n"
           "[fonts]\n"
           "100%=yes\n"
           "[PCS,1]\n"
           "_DDEOnline=HPCORE\n"
           "_DDEOnline=SECOND\n"
           "[PCS, 2]\n"
           "_ddeonline = HPCORE2 \n"
           "[PCS,3]\n"
           "_DDEOnline=bad|name\n"
           "[PCS,x]\n"
           "_DDEOnline=NOPE\n"
           "[PCS,1]\n"
           "Other=1\n")


def _ini(tmp_path, encoding="cp1252"):
    p = tmp_path / "win.ini"
    p.write_text(WIN_INI, encoding=encoding)
    return str(p)


def test_dde_services_tolerates_win_ini_quirks(tmp_path):
    assert probe.dde_services(_ini(tmp_path)) == {1: "HPCORE", 2: "HPCORE2", 3: "bad|name"}


def test_utf16_with_bom(tmp_path):
    assert probe.dde_services(_ini(tmp_path, "utf-16")) == {1: "HPCORE", 2: "HPCORE2",
                                                            3: "bad|name"}


def test_service_for_an_instrument(tmp_path):
    p = _ini(tmp_path)
    assert probe.dde_service_from_win_ini(1, path=p) == "HPCORE"
    assert probe.dde_service_from_win_ini(2, path=p) == "HPCORE2"
    assert probe.dde_service_from_win_ini(3, path=p) is None          # not a valid name
    assert probe.dde_service_from_win_ini(4, path=p) is None
    assert probe.dde_service_from_win_ini(1, path=str(tmp_path / "none.ini")) is None


def test_win_ini_path():
    assert probe.win_ini_path({"WINDIR": "D:\\Win"}) == os.path.join("D:\\Win", "win.ini")
    assert probe.win_ini_path({"SystemRoot": "E:\\W"}) == os.path.join("E:\\W", "win.ini")
    assert probe.win_ini_path({}) == os.path.join("C:\\Windows", "win.ini")


def test_main_reports_without_executing(tmp_path, cs):
    out = io.StringIO()
    rc = probe.main(["--win-ini", _ini(tmp_path), "--instrument", "1"],
                    transport_factory=lambda service: cs, out=out)
    text = out.getvalue()
    assert rc == 0
    for part in ("[PCS,1] _DDEOnline=HPCORE", "service: HPCORE", "SYSTEM Status", "READY",
                 "ACQSTATUS$", "STANDBY", "_InstName$", "GC2", "_MethFile$", "DIESEL.M",
                 "result: connected"):
        assert part in text, part
    assert cs.executed == [] and cs.closes == 1


def test_main_service_argument_wins(tmp_path, cs):
    seen = []
    out = io.StringIO()
    probe.main(["--win-ini", _ini(tmp_path), "--service", "OTHER"],
               transport_factory=lambda s: seen.append(s) or cs, out=out)
    assert seen == ["OTHER"]


def test_main_chemstation_closed(tmp_path, cs):
    cs.quit()
    out = io.StringIO()
    rc = probe.main(["--win-ini", _ini(tmp_path)], transport_factory=lambda s: cs, out=out)
    assert rc == 1
    assert "ERROR DdeNoServer" in out.getvalue() and "no answer from ChemStation" in out.getvalue()


def test_main_no_service(tmp_path):
    out = io.StringIO()
    assert probe.main(["--win-ini", str(tmp_path / "none.ini")], out=out) == 2
    assert "no usable DDE service name for instrument 1" in out.getvalue()
    assert probe.main(["--win-ini", _ini(tmp_path), "--instrument", "9"], out=io.StringIO()) == 2


def test_main_dde_unavailable(tmp_path):
    def boom(service):
        raise DdeError("DDE needs Windows")
    out = io.StringIO()
    assert probe.main(["--win-ini", _ini(tmp_path)], transport_factory=boom, out=out) == 1
    assert "cannot start DDE: DDE needs Windows" in out.getvalue()
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_probe.py -q`
Expected: FAIL — `ImportError: cannot import name 'probe'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/probe.py`:

```python
"""``python -m gc_agent.chemstation.probe``: phase 0's read-only check of
ChemStation's DDE server (spec §4, §20 step 2).

It reads the service name from ``%WINDIR%\\win.ini`` ``[PCS,<n>]``
``_DDEOnline`` (never hard-coded), connects, reads SYSTEM's Topics,
SysItems and Status and every status variable the poller reads, prints one
line each and exits: 0 connected, 1 no answer, 2 no service name. It never
executes a command.

win.ini is read with a tolerant line reader rather than configparser:
win.ini can have lines before the first section, duplicate sections and
``%`` signs, which configparser refuses or interpolates."""
from __future__ import annotations

import argparse
import os
import sys

from . import rules
from .poller import STATUS_ITEMS
from .transport import TOPIC_CPNOWAIT, TOPIC_SYSTEM, DdeError

SYSTEM_ITEMS = ("Topics", "SysItems", "Status")
MAX_INI_BYTES = 1024 * 1024


def win_ini_path(env=None):
    env = os.environ if env is None else env
    base = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    return os.path.join(base, "win.ini")


def _decode(data):
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    return data.decode("cp1252", "replace")


def read_sections(text):
    """{section (spaces removed, casefolded): {key (casefolded): value}}.
    Lines outside a section, comments and lines without '=' are skipped;
    for a duplicate section or key the first value wins."""
    out = {}
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if not s or s[0] in ";#":
            continue
        if s.startswith("[") and s.endswith("]"):
            cur = out.setdefault(s[1:-1].replace(" ", "").casefold(), {})
            continue
        if cur is None or "=" not in s:
            continue
        k, v = s.split("=", 1)
        cur.setdefault(k.strip().casefold(), v.strip())
    return out


def dde_services(path=None, env=None):
    """{instrument number: _DDEOnline value} for every [PCS,n] in win.ini."""
    p = path or win_ini_path(env)
    try:
        with open(p, "rb") as fh:
            data = fh.read(MAX_INI_BYTES)
    except OSError:
        return {}
    out = {}
    for name, keys in read_sections(_decode(data)).items():
        if not name.startswith("pcs,"):
            continue
        try:
            n = int(name[4:])
        except ValueError:
            continue
        v = keys.get("_ddeonline")
        if v:
            out[n] = v
    return out


def dde_service_from_win_ini(instrument, path=None, env=None):
    """The DDE service for ChemStation instrument *instrument*, or None
    (absent, or not a valid service name)."""
    v = dde_services(path, env).get(instrument)
    return v if v is not None and rules.valid_dde_service(v) else None


def _read(t, topic, item, label, out):
    try:
        v = t.request(topic, item)
    except DdeError as exc:
        out.write("%-22s ERROR %s: %s\n" % (label, type(exc).__name__, exc))
        return None
    out.write("%-22s %s\n" % (label, v))
    return v


def run(t, out):
    """Read SYSTEM's items and the status variables, one line each.
    Returns {label: value or None}. Never executes."""
    got = {}
    for item in SYSTEM_ITEMS:
        label = "SYSTEM " + item
        got[label] = _read(t, TOPIC_SYSTEM, item, label, out)
    for _key, item in STATUS_ITEMS:
        got[item] = _read(t, TOPIC_CPNOWAIT, item, item, out)
    return got


def main(argv=None, transport_factory=None, env=None, out=None):
    ap = argparse.ArgumentParser(prog="python -m gc_agent.chemstation.probe",
                                 description="Read-only check of ChemStation's DDE server.")
    ap.add_argument("--instrument", type=int, default=1, help="ChemStation instrument (1-8)")
    ap.add_argument("--service", default=None, help="DDE service name (default: win.ini)")
    ap.add_argument("--win-ini", default=None, help="path to win.ini (default %%WINDIR%%)")
    a = ap.parse_args(argv)
    out = out or sys.stdout
    if not rules.valid_instrument_number(a.instrument):
        out.write("--instrument must be 1-8\n")
        return 2
    path = a.win_ini or win_ini_path(env)
    services = dde_services(path)
    out.write("win.ini: %s\n" % path)
    if services:
        for n in sorted(services):
            out.write("  [PCS,%d] _DDEOnline=%s\n" % (n, services[n]))
    else:
        out.write("  no [PCS,n] section with _DDEOnline\n")
    service = a.service if a.service is not None else services.get(a.instrument)
    if not service or not rules.valid_dde_service(service):
        out.write("no usable DDE service name for instrument %d\n" % a.instrument)
        return 2
    out.write("service: %s\n" % service)
    if transport_factory is None:
        from .dde import DdeTransport
        transport_factory = DdeTransport
    try:
        t = transport_factory(service)
    except DdeError as exc:
        out.write("cannot start DDE: %s\n" % exc)
        return 1
    try:
        got = run(t, out)
    finally:
        t.close()
    ok = got.get("SYSTEM Status") is not None
    out.write("result: %s\n" % ("connected" if ok else "no answer from ChemStation"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_probe.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/probe.py tests/agent/test_cs_probe.py
git commit -m "v9 A: probe (win.ini service name, read-only DDE report)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A9: ops.py, the command builders and the one sender

**Files:**
- Create: `agent/gc_agent/chemstation/ops.py`
- Test: `tests/agent/test_cs_ops.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_ops.py`:

```python
import logging

import pytest

from gc_agent.chemstation import ops
from gc_agent.chemstation.transport import DdeError

HOSTILE = ['X.M"; Print "x', "A.M\n", 'a"b', "a\nb", " x", "x" * 41, "../x", "a b;c",
           None, -5, True, ["A.M"]]


def test_builders_exact_strings(phase0_done):
    assert ops._cmd_load_method("DIESEL.M") == 'LoadMethod _MethPath$, "DIESEL.M"'
    assert ops._cmd_set_sample("40329") == '_SAMPLE$ = "40329"'
    assert ops._cmd_set_sample("Blank") == '_SAMPLE$ = "Blank"'
    assert ops._cmd_set_vial(13) == "TESTVIAL = 13"
    assert ops._cmd_run_method("GC2_R000417") == 'RunMethod _DataPath$,, "GC2_R000417"'
    assert ops._cmd_abort() == "TESTABORT"


@pytest.mark.parametrize("value", HOSTILE)
def test_builders_refuse_hostile_values(value, phase0_done):
    for build in (ops._cmd_load_method, ops._cmd_set_sample, ops._cmd_run_method,
                  ops._cmd_set_vial):
        with pytest.raises(ops.BadArgument):
            build(value)


@pytest.mark.parametrize("vial", [0, 151, -1, True, "3", 2.0, None])
def test_vial_bounds(vial, phase0_done):
    with pytest.raises(ops.BadArgument):
        ops._cmd_set_vial(vial)


def test_phase0_refuses_vial_and_abort():
    assert ops.VIAL_VARIABLE is None and ops.ABORT_COMMAND is None
    assert ops.PHASE0 == "not confirmed on this ChemStation yet (phase 0)"
    with pytest.raises(ops.Refused) as ei:
        ops._cmd_set_vial(3)
    assert ei.value.reason == ops.PHASE0
    with pytest.raises(ops.Refused):
        ops._cmd_abort()
    assert ops.supported("load-method") is True
    assert ops.supported("run-vial") is False and ops.supported("abort") is False
    assert ops.supported("run-macro") is False


def test_supported_after_phase0(phase0_done):
    assert ops.supported("run-vial") and ops.supported("abort")


@pytest.mark.parametrize("const", ['X"; Print', "1ABC", "A B", 7])
def test_a_bad_phase0_constant_is_refused(monkeypatch, const):
    monkeypatch.setattr(ops, "VIAL_VARIABLE", const)
    monkeypatch.setattr(ops, "ABORT_COMMAND", const if const != "A B" else 'A"')
    with pytest.raises(ops.Refused):
        ops._cmd_set_vial(3)
    with pytest.raises(ops.Refused):
        ops._cmd_abort()


def test_send_logs_every_command_and_calls_execute(cs, caplog):
    caplog.set_level(logging.INFO, logger="gc_agent.chemstation.ops")
    ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)
    assert cs.executed == [("CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)]
    assert 'DDE execute CPNOWAIT: _SAMPLE$ = "40329"' in caplog.text


def test_send_logs_and_reraises_dde_errors(cs, caplog):
    cs.dde_fault = "error"
    with pytest.raises(DdeError):
        ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)
    assert "failed" in caplog.text
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops.py -q`
Expected: FAIL — `ImportError: cannot import name 'ops'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/ops.py`:

```python
"""The allowlist (spec §4): the ONLY module that builds ChemStation command
strings and the only one that sends them (``_send``, which logs every one).

Each command comes from a ``_cmd_*`` builder that takes one argument and
validates it with rules.py before anything is formatted; the AST test
(tests/agent/test_cs_ops_ast.py) proves no other code reaches
``Transport.execute``. Ops: load-method, run-vial, abort.

Phase 0 (master §9): VIAL_VARIABLE and ABORT_COMMAND stay None until the
probe and a supervised try on GC-2 confirm them; until then run-vial and
abort refuse with PHASE0 and the heartbeat says vial_supported /
abort_supported false."""
from __future__ import annotations

import logging
import os
import re

from . import rules
from .poller import is_idle, is_running, not_ready, read_status
from .transport import TOPIC_CPNOWAIT, TOPIC_CPWAIT, DdeError, DdeTimeout

log = logging.getLogger("gc_agent.chemstation.ops")

VIAL_VARIABLE = None
ABORT_COMMAND = None
PHASE0 = "not confirmed on this ChemStation yet (phase 0)"
CONSENT_OFF = "remote control is off at this PC (tray: Allow remote control)"
_VARIABLE_RE = re.compile(r"_?[A-Za-z][A-Za-z0-9_]{0,31}")
_ABORT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")

LOAD_TIMEOUT_S = 60
NOWAIT_TIMEOUT_S = 10
RUN_START_CHECK_S = 60
ABORT_CHECK_S = 120
CP_BUSY_REFUSE_S = 60

READY = "ready"
WAIT = "wait"
REFUSE = "refuse"


class OpError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class BadArgument(OpError):
    """An argument failed rules.py; nothing was sent."""


class Refused(OpError):
    """A real fault, consent off or phase 0; nothing was sent."""


class NotReady(OpError):
    """ChemStation is idle but not ready; nothing was sent: wait."""


class Failed(OpError):
    """A command could not be sent, or its post-check failed."""


def supported(op):
    if op == "run-vial":
        return VIAL_VARIABLE is not None
    if op == "abort":
        return ABORT_COMMAND is not None
    return op == "load-method"


# ── the command builders: one validated argument each ─────────────────────
def _cmd_load_method(method):
    if not rules.valid_method(method):
        raise BadArgument("bad method name %r" % (method,))
    return 'LoadMethod _MethPath$, "%s"' % method


def _cmd_set_sample(name):
    if not rules.valid_sample_name(name):
        raise BadArgument("bad sample name %r" % (name,))
    return '_SAMPLE$ = "%s"' % name


def _cmd_set_vial(vial):
    if not rules.valid_vial(vial, rules.TRAY_MAX):
        raise BadArgument("bad vial %r" % (vial,))
    if not isinstance(VIAL_VARIABLE, str) or not _VARIABLE_RE.fullmatch(VIAL_VARIABLE):
        raise Refused(PHASE0)
    return "%s = %d" % (VIAL_VARIABLE, vial)


def _cmd_run_method(data_file):
    if not rules.valid_data_file(data_file):
        raise BadArgument("bad data file name %r" % (data_file,))
    return 'RunMethod _DataPath$,, "%s"' % data_file


def _cmd_abort():
    if not isinstance(ABORT_COMMAND, str) or not _ABORT_RE.fullmatch(ABORT_COMMAND):
        raise Refused(PHASE0)
    return ABORT_COMMAND


def _send(t, topic, command, wait, timeout_s):
    """The one place a command reaches ChemStation. Every one is logged."""
    log.info("DDE execute %s: %s", topic, command)
    try:
        t.execute(topic, command, wait, timeout_s)
    except DdeError as exc:
        log.warning("DDE execute %s failed: %s (%s)", topic, command, exc)
        raise
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/ops.py tests/agent/test_cs_ops.py
git commit -m "v9 A: ops.py command builders and the logged sender" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A10: ops.interlock, wait versus refuse

**Files:**
- Modify: `agent/gc_agent/chemstation/ops.py`
- Test: `tests/agent/test_cs_ops.py`

- [ ] **Step 1: Write the failing test** — append to `tests/agent/test_cs_ops.py`:

```python
from cs_kit import status  # noqa: E402


@pytest.mark.parametrize("st,kw,verdict,why", [
    (status("STANDBY"), {}, "ready", "ready"),
    (status("NOTREADY"), {}, "wait", "not ready (NOTREADY)"),
    (status("PRERUN", 0), {}, "wait", "not ready (PRERUN)"),
    (status("STANDBY", cp="BUSY"), {"busy_for_s": 30}, "wait", "command processor is busy"),
    (status("STANDBY", cp="BUSY"), {"busy_for_s": 61}, "refuse", "busy for over 60 s"),
    (status("STANDBY", seq=1), {}, "refuse", "sequence is running"),
    (status("PRERUN", 1), {}, "refuse", "a method is running"),
    (status("RUN", 1), {}, "refuse", "a method is running"),
    (status("ERROR", 0), {}, "refuse", "ChemStation is in ERROR"),
    (status("BREAK", 0), {}, "refuse", "ChemStation is in BREAK"),
    (status("POSTRUN", 0), {}, "refuse", "ChemStation is in POSTRUN"),
    (status("STANDBY", inst="GC1"), {"expected_inst": "GC2"}, "refuse", "instrument is 'GC1'"),
    (status("STANDBY", inst=" gc2 "), {"expected_inst": "GC2"}, "ready", "ready"),
    (status("STANDBY", inst="GC 2"), {"expected_inst": " gc 2 "}, "ready", "ready"),
    (status("STANDBY", inst=None), {"expected_inst": "GC2"}, "refuse", "instrument is None"),
    (status("STANDBY", mon=None), {}, "refuse", "could not be read"),
])
def test_interlock_table(st, kw, verdict, why):
    v, reason = ops.interlock(st, consent=True, **kw)
    assert v == verdict and why in reason, (v, reason)


def test_consent_off_refuses_first():
    v, reason = ops.interlock(status("STANDBY"), consent=False)
    assert (v, reason) == ("refuse", ops.CONSENT_OFF)
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops.py -q`
Expected: FAIL — `AttributeError: module 'gc_agent.chemstation.ops' has no attribute 'interlock'`.

- [ ] **Step 3: Implement** — append to `agent/gc_agent/chemstation/ops.py`:

```python
def _same_name(a, b):
    """ChemStation's instrument name vs the hub's: trimmed and casefolded."""
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def interlock(st, consent, expected_inst=None, busy_for_s=0.0):
    """Spec §4's interlocks on a fresh read -> (READY | WAIT | REFUSE, reason).

    Refuse (a real fault): consent off; SYSTEM BUSY for over 60 s;
    _SequenceOn 1 or _MethodOn 1 (or unreadable); _InstName$ not the hub's
    instrument_name; ERROR/BREAK or any other non-idle state. Wait (keep the
    go): NOTREADY, or PRERUN with _MethodOn 0 (the oven cooling), or SYSTEM
    BUSY for up to 60 s."""
    if not consent:
        return REFUSE, CONSENT_OFF
    if st.get("cp_status") == "BUSY" and busy_for_s > CP_BUSY_REFUSE_S:
        return REFUSE, ("ChemStation's command processor has been busy for over %d s"
                        % CP_BUSY_REFUSE_S)
    if st.get("sequence_on") == 1:
        return REFUSE, "a ChemStation sequence is running"
    if st.get("method_on") == 1:
        return REFUSE, "a method is running in ChemStation"
    if st.get("sequence_on") is None or st.get("method_on") is None:
        return REFUSE, "ChemStation's _MethodOn or _SequenceOn could not be read"
    if expected_inst is not None and not _same_name(st.get("inst_name"), expected_inst):
        return REFUSE, ("ChemStation's instrument is %r, the hub sent %r"
                        % (st.get("inst_name"), expected_inst))
    acq = st.get("acq_status")
    if acq in ("ERROR", "BREAK"):
        return REFUSE, "ChemStation is in %s" % acq
    if not_ready(st):
        return WAIT, "ChemStation is not ready (%s)" % acq
    if st.get("cp_status") == "BUSY":
        return WAIT, "ChemStation's command processor is busy"
    if acq == "STANDBY":
        return READY, "ready"
    return REFUSE, "ChemStation is in %s" % (acq or "an unknown state")
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/ops.py tests/agent/test_cs_ops.py
git commit -m "v9 A: ops.interlock (wait vs refuse, spec 4)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A11: ops load-method, run-vial and abort, with their post-checks

**Files:**
- Modify: `agent/gc_agent/chemstation/ops.py`
- Test: `tests/agent/test_cs_ops.py`

- [ ] **Step 1: Write the failing test** — append to `tests/agent/test_cs_ops.py`:

```python
from gc_agent.chemstation.poller import read_status  # noqa: E402
from gc_agent.chemstation.transport import Transport  # noqa: E402

RUN = dict(name="40329", vial=13, data_file="GC2_R000417", expected_inst="GC2")
LOAD_GAS = ("CPWAIT", 'LoadMethod _MethPath$, "GASOLINE.M"', True, 60)


class FailOn(Transport):
    """Delegates to the fake, but the n-th execute raises a DdeError."""

    def __init__(self, inner, n):
        self.inner, self.n, self.calls = inner, n, 0

    def request(self, topic, item):
        return self.inner.request(topic, item)

    def execute(self, topic, command, wait, timeout_s):
        self.calls += 1
        if self.calls == self.n:
            raise DdeError("boom")
        return self.inner.execute(topic, command, wait, timeout_s)


def test_load_method(cs):
    after = ops.load_method(cs, "GASOLINE.M", consent=True)
    assert after["method"] == "GASOLINE.M"
    assert cs.executed == [LOAD_GAS]


@pytest.mark.parametrize("setup,exc,why", [
    (lambda cs: None, ops.Refused, ops.CONSENT_OFF),
    (lambda cs: setattr(cs, "force", ("RUN", 1)), ops.Refused, "running"),
    (lambda cs: setattr(cs, "sequence_on", 1), ops.Refused, "running"),
    (lambda cs: setattr(cs, "force", ("ERROR", 0)), ops.Refused, "ERROR"),
])
def test_load_method_refusals_send_nothing(cs, setup, exc, why):
    setup(cs)
    consent = why != ops.CONSENT_OFF
    with pytest.raises(exc) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=consent)
    assert why in ei.value.reason and cs.executed == []


def test_load_method_bad_name_sends_nothing(cs):
    with pytest.raises(ops.BadArgument):
        ops.load_method(cs, 'X.M"; Print "', consent=True)
    assert cs.executed == []


def test_load_method_checks_the_method_folder(cs, tmp_path):
    cs.meth_path = str(tmp_path)
    with pytest.raises(ops.Refused) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=True)
    assert "is not in" in ei.value.reason and cs.executed == []
    (tmp_path / "GASOLINE.M").mkdir()
    ops.load_method(cs, "GASOLINE.M", consent=True)
    assert cs.executed == [LOAD_GAS]


def test_load_method_timeout_and_dde_error(cs):
    cs.load_seconds = 90
    with pytest.raises(ops.Failed) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=True)
    assert "did not finish within 60 s" in ei.value.reason
    with pytest.raises(ops.Failed):
        ops.load_method(cs, "NOPE.M", consent=True)


def test_load_method_post_check(cs):
    reads = iter([status(), status(method="DIESEL.M")])
    with pytest.raises(ops.Failed) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=True, read=lambda t: next(reads))
    assert "shows method DIESEL.M after loading GASOLINE.M" in ei.value.reason


def test_run_vial_sends_exactly_three_commands(cs, clock, phase0_done, caplog):
    caplog.set_level(logging.INFO, logger="gc_agent.chemstation.ops")
    ops.run_vial(cs, consent=True, **RUN)
    assert cs.executed == [("CPNOWAIT", '_SAMPLE$ = "40329"', False, 10),
                           ("CPNOWAIT", "TESTVIAL = 13", False, 10),
                           ("CPNOWAIT", 'RunMethod _DataPath$,, "GC2_R000417"', False, 10)]
    for cmd in ('_SAMPLE$ = "40329"', "TESTVIAL = 13", 'RunMethod _DataPath$,, "GC2_R000417"'):
        assert cmd in caplog.text
    clock.advance(1)
    assert ops.run_started(read_status(cs))
    assert (cs.runs[0]["sample"], cs.runs[0]["vial"]) == ("40329", 13)


def test_run_vial_phase0_refuses_before_anything(cs):
    with pytest.raises(ops.Refused) as ei:
        ops.run_vial(cs, consent=True, **RUN)
    assert ei.value.reason == ops.PHASE0 and cs.executed == [] and cs.requests == []


@pytest.mark.parametrize("over", [{"name": 'a"b'}, {"vial": 0}, {"data_file": "a b"},
                                  {"vial": 151}, {"name": None}])
def test_run_vial_bad_arguments_send_nothing(cs, phase0_done, over):
    kw = dict(RUN, **over)
    with pytest.raises(ops.BadArgument):
        ops.run_vial(cs, consent=True, **kw)
    assert cs.executed == []


@pytest.mark.parametrize("setup,kw,exc", [
    (lambda cs: None, {"consent": False}, ops.Refused),
    (lambda cs: setattr(cs, "force", ("NOTREADY", 0)), {}, ops.NotReady),
    (lambda cs: setattr(cs, "force", ("RUN", 1)), {}, ops.Refused),
    (lambda cs: setattr(cs, "sequence_on", 1), {}, ops.Refused),
    (lambda cs: setattr(cs, "inst_name", "GC1"), {}, ops.Refused),
    (lambda cs: setattr(cs, "force", ("ERROR", 0)), {}, ops.Refused),
    (lambda cs: cs.set_cp_busy(300), {"busy_for_s": 61}, ops.Refused),
    (lambda cs: cs.set_cp_busy(300), {"busy_for_s": 5}, ops.NotReady),
])
def test_run_vial_interlocks_send_nothing(cs, phase0_done, setup, kw, exc):
    kw = dict(kw)
    setup(cs)
    args = dict(RUN, consent=kw.pop("consent", True), **kw)
    with pytest.raises(exc):
        ops.run_vial(cs, **args)
    assert cs.executed == []


def test_run_vial_refuses_an_existing_data_file(cs, phase0_done, tmp_path):
    cs.data_path = str(tmp_path)
    (tmp_path / "GC2_R000417.D").mkdir()
    with pytest.raises(ops.Refused) as ei:
        ops.run_vial(cs, consent=True, **RUN)
    assert "already exists" in ei.value.reason and cs.executed == []


@pytest.mark.parametrize("n,why", [(1, "nothing was started"), (2, "nothing was started"),
                                   (3, "may have started")])
def test_run_vial_dde_failure(cs, phase0_done, n, why):
    t = FailOn(cs, n)
    with pytest.raises(ops.Failed) as ei:
        ops.run_vial(t, consent=True, **RUN)
    assert why in ei.value.reason


def test_post_checks():
    assert not ops.run_started(status("STANDBY")) and not ops.run_started(None)
    assert ops.run_started(status("PRERUN", 1)) and ops.run_started(status("NOTREADY", 1))
    assert ops.abort_done(status("STANDBY")) and ops.abort_done(status("NOTREADY"))
    assert not ops.abort_done(status("RUN", 1)) and not ops.abort_done(None)


def test_abort(cs, clock, phase0_done):
    ops.run_vial(cs, consent=True, **RUN)
    clock.advance(60)
    ops.abort(cs, consent=True)
    assert cs.executed[-1] == ("CPNOWAIT", "TESTABORT", False, 10)
    assert ops.abort_done(read_status(cs))


def test_abort_refusals(cs):
    with pytest.raises(ops.Refused) as ei:
        ops.abort(cs, consent=True)
    assert ei.value.reason == ops.PHASE0
    assert cs.executed == []


def test_abort_consent_off(cs, phase0_done):
    with pytest.raises(ops.Refused):
        ops.abort(cs, consent=False)
    assert cs.executed == []
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops.py -q`
Expected: FAIL — `AttributeError: module 'gc_agent.chemstation.ops' has no attribute 'load_method'`.

- [ ] **Step 3: Implement** — append to `agent/gc_agent/chemstation/ops.py`:

```python
# ── post-checks (evaluated by the runner and executor on later reads) ─────
def run_started(st):
    """run-vial's post-check: ACQSTATUS$ left STANDBY (within RUN_START_CHECK_S)."""
    return st is not None and st.get("acq_status") not in (None, "STANDBY")


def abort_done(st):
    """abort's post-check: idle (within ABORT_CHECK_S)."""
    return st is not None and is_idle(st)


def _folder_lacks(path, name):
    """True only when *path* is a readable folder without *name* in it."""
    return bool(path) and os.path.isdir(path) and not os.path.exists(os.path.join(path, name))


def _folder_has(path, name):
    return bool(path) and os.path.isdir(path) and os.path.exists(os.path.join(path, name))


# ── the ops ───────────────────────────────────────────────────────────────
def load_method(t, method, consent, read=read_status):
    """load-method: LoadMethod (CPWAIT, 60 s), then _MethFile$ must show it.
    Returns the status read after. Refused/BadArgument send nothing."""
    if not consent:
        raise Refused(CONSENT_OFF)
    load_cmd = _cmd_load_method(method)
    st = read(t)
    if st.get("sequence_on") == 1 or st.get("method_on") == 1 or is_running(st):
        raise Refused("ChemStation is running (%s); the method was not changed"
                      % st.get("acq_status"))
    if st.get("acq_status") in ("ERROR", "BREAK"):
        raise Refused("ChemStation is in %s" % st.get("acq_status"))
    if _folder_lacks(st.get("meth_path"), method):
        raise Refused("%s is not in %s" % (method, st.get("meth_path")))
    try:
        _send(t, TOPIC_CPWAIT, load_cmd, True, LOAD_TIMEOUT_S)
    except DdeTimeout:
        raise Failed("loading %s did not finish within %d s" % (method, LOAD_TIMEOUT_S))
    except DdeError as exc:
        raise Failed("loading %s failed: %s" % (method, exc))
    after = read(t)
    if (after.get("method") or "").casefold() != method.casefold():
        raise Failed("ChemStation shows method %s after loading %s" % (after.get("method"), method))
    return after


def run_vial(t, name, vial, data_file, consent, expected_inst, busy_for_s=0.0, read=read_status):
    """run-vial: set the sample name and the vial, then start the run
    (CPNOWAIT). Every argument is validated before anything is sent.
    Raises NotReady (idle but not ready: keep waiting), Refused (a fault,
    consent off, phase 0), BadArgument, or Failed. Returns the status read
    before. The post-check (run_started within RUN_START_CHECK_S) is the
    caller's."""
    if VIAL_VARIABLE is None:
        raise Refused(PHASE0)
    if not consent:
        raise Refused(CONSENT_OFF)
    sample_cmd = _cmd_set_sample(name)
    vial_cmd = _cmd_set_vial(vial)
    run_cmd = _cmd_run_method(data_file)
    st = read(t)
    verdict, reason = interlock(st, consent, expected_inst=expected_inst, busy_for_s=busy_for_s)
    if verdict == WAIT:
        raise NotReady(reason)
    if verdict == REFUSE:
        raise Refused(reason)
    if _folder_has(st.get("data_path"), data_file + ".D"):
        raise Refused("%s.D already exists in %s" % (data_file, st.get("data_path")))
    try:
        _send(t, TOPIC_CPNOWAIT, sample_cmd, False, NOWAIT_TIMEOUT_S)
        _send(t, TOPIC_CPNOWAIT, vial_cmd, False, NOWAIT_TIMEOUT_S)
    except DdeError as exc:
        raise Failed("could not set up the run (%s); nothing was started" % exc)
    try:
        _send(t, TOPIC_CPNOWAIT, run_cmd, False, NOWAIT_TIMEOUT_S)
    except DdeError as exc:
        raise Failed("the run command failed (%s); ChemStation may have started it" % exc)
    return st


def abort(t, consent, read=read_status):
    """abort: Run Control's abort (CPNOWAIT). Returns the status read before.
    The post-check (abort_done within ABORT_CHECK_S) is the caller's."""
    if ABORT_COMMAND is None:
        raise Refused(PHASE0)
    if not consent:
        raise Refused(CONSENT_OFF)
    abort_cmd = _cmd_abort()
    st = read(t)
    try:
        _send(t, TOPIC_CPNOWAIT, abort_cmd, False, NOWAIT_TIMEOUT_S)
    except DdeError as exc:
        raise Failed("the abort could not be sent: %s" % exc)
    return st
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/ops.py tests/agent/test_cs_ops.py
git commit -m "v9 A: ops load-method, run-vial, abort with interlocks and post-checks" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A12: The AST test, no command text from anything but validated arguments

**Files:**
- Test: `tests/agent/test_cs_ops_ast.py`

The proof has five parts: (1) across every `agent/**/*.py`, the only call `<x>.execute(...)` with three or more arguments (sqlite's take one or two) is inside `ops._send`, and no source holds the string `"execute"` (no `getattr` way round); (2) outside `ops.py`, nothing names `_send` or a `_cmd_*` builder; (3) every `_send` call's command is a `_cmd_*` call, or a local name assigned exactly once from one; (4) every builder takes at most one parameter, validates it first with `rules.valid_*` (else raises), returns one `%`-format whose names are only that parameter and UPPERCASE module constants, and checks each such constant with a regex `fullmatch` first; (5) `ops.py` has no f-string, and every non-docstring string holding `LoadMethod `, `RunMethod ` or `_SAMPLE$ =` sits inside a builder. Task A26 adds part (6): runner, executor and bridge pass no built string into `ops`.

- [ ] **Step 1: Write the test** — `tests/agent/test_cs_ops_ast.py`:

```python
"""Spec §17 "Allowlist only": no code path from a hub payload to command
text. See lane-A plan Task A12 for the six parts of the proof."""
import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
AGENT = REPO / "agent" / "gc_agent"
CS = AGENT / "chemstation"
OPS = CS / "ops.py"
BUILDERS = {"_cmd_load_method", "_cmd_set_sample", "_cmd_set_vial", "_cmd_run_method",
            "_cmd_abort"}
COMMAND_WORDS = ("LoadMethod ", "RunMethod ", "_SAMPLE$ =")


def _tree(p):
    return ast.parse(p.read_text(encoding="utf-8"), filename=str(p))


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _function_of(node, parents):
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    return None


def _sources():
    return sorted(AGENT.rglob("*.py"))


def test_only_ops_send_calls_execute():
    found = 0
    for p in _sources():
        tree = _tree(p)
        parents = _parents(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "execute":
                pytest.fail("%s:%d names 'execute' as a string" % (p, node.lineno))
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "execute" and len(node.args) + len(node.keywords) >= 3):
                fn = _function_of(node, parents)
                assert p == OPS and fn is not None and fn.name == "_send", \
                    "%s:%d calls .execute(...)" % (p, node.lineno)
                found += 1
    assert found == 1


def test_nobody_else_touches_the_sender_or_the_builders():
    for p in _sources():
        if p == OPS:
            continue
        for node in ast.walk(_tree(p)):
            name = (node.id if isinstance(node, ast.Name) else node.attr
                    if isinstance(node, ast.Attribute) else node.name
                    if isinstance(node, ast.alias) else None)
            if name and (name == "_send" or name.startswith("_cmd_")):
                pytest.fail("%s:%d uses %s" % (p, node.lineno, name))


def test_every_send_carries_a_builder_result():
    tree = _tree(OPS)
    parents = _parents(tree)
    builders = {f.name for f in tree.body if isinstance(f, ast.FunctionDef)
                and f.name.startswith("_cmd_")}
    assert builders == BUILDERS
    sends = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "_send"]
    assert len(sends) >= 5
    for call in sends:
        assert len(call.args) == 5 and not call.keywords, ast.dump(call)
        cmd = call.args[2]
        if isinstance(cmd, ast.Call):
            assert isinstance(cmd.func, ast.Name) and cmd.func.id in builders
            continue
        assert isinstance(cmd, ast.Name), ast.dump(cmd)
        fn = _function_of(call, parents)
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
        assert cmd.id not in params, "%s is a parameter of %s" % (cmd.id, fn.name)
        stores = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == cmd.id
                  and isinstance(n.ctx, ast.Store)]
        assert len(stores) == 1, "%s is bound %d times in %s" % (cmd.id, len(stores), fn.name)
        stmt = parents[stores[0]]
        assert isinstance(stmt, ast.Assign) and stmt.targets == [stores[0]]
        v = stmt.value
        assert isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in builders


def test_each_builder_validates_its_argument_first():
    tree = _tree(OPS)
    for f in tree.body:
        if not (isinstance(f, ast.FunctionDef) and f.name.startswith("_cmd_")):
            continue
        a = f.args
        params = [x.arg for x in a.args]
        assert len(params) <= 1 and not a.kwonlyargs and not a.vararg and not a.kwarg \
            and not a.defaults, f.name
        body = [s for s in f.body if not (isinstance(s, ast.Expr)
                                          and isinstance(s.value, ast.Constant))]
        if params:
            first = body[0]
            assert isinstance(first, ast.If) and not first.orelse, f.name
            assert isinstance(first.test, ast.UnaryOp) and isinstance(first.test.op, ast.Not)
            call = first.test.operand
            assert (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == "rules"
                    and call.func.attr.startswith("valid_")), f.name
            assert isinstance(call.args[0], ast.Name) and call.args[0].id == params[0]
            assert isinstance(first.body[0], ast.Raise)
        rets = [n for n in ast.walk(f) if isinstance(n, ast.Return)]
        assert len(rets) == 1, f.name
        consts = set()
        for n in ast.walk(rets[0].value):
            assert not isinstance(n, (ast.Call, ast.JoinedStr, ast.Attribute)), f.name
            if isinstance(n, ast.Name):
                assert n.id in params or n.id.isupper(), (f.name, n.id)
                if n.id not in params:
                    consts.add(n.id)
        for c in consts:
            assert any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                       and n.func.attr == "fullmatch"
                       and any(isinstance(x, ast.Name) and x.id == c for x in n.args)
                       for n in ast.walk(f)), "%s returns %s unchecked" % (f.name, c)


def test_no_fstrings_and_command_words_only_in_builders():
    tree = _tree(OPS)
    parents = _parents(tree)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.JoinedStr), "ops.py:%d uses an f-string" % node.lineno
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and any(w in node.value for w in COMMAND_WORDS)
                and not isinstance(parents.get(node), ast.Expr)):
            fn = _function_of(node, parents)
            assert fn is not None and fn.name in BUILDERS, "ops.py:%d" % node.lineno


def test_hostile_payloads_never_reach_chemstation(cs, phase0_done):
    from gc_agent.chemstation import ops
    hostile = ['40329"\nRunMacro "evil.mac', 'x"; LoadMethod _MethPath$, "EVIL.M',
               "A" * 500, "‮40329", "40329\r"]
    for h in hostile:
        for kw in ({"name": h}, {"data_file": h}):
            args = dict(name="40329", vial=1, data_file="GC2_R1", consent=True,
                        expected_inst="GC2")
            args.update(kw)
            with pytest.raises(ops.BadArgument):
                ops.run_vial(cs, **args)
        with pytest.raises(ops.BadArgument):
            ops.load_method(cs, h, consent=True)
    assert cs.executed == []
```

- [ ] **Step 2: Run it** — this task proves properties of code already written, so it is expected to pass at once; to see it fail, temporarily add `t.execute(TOPIC_CPNOWAIT, "x", False, 1)` as the last line before `return after` in `ops.load_method` and run:

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops_ast.py -q`
Expected with the planted line: FAIL in `test_only_ops_send_calls_execute` (`ops.py:<n> calls .execute(...)`). Remove the line.

- [ ] **Step 3: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops_ast.py -q`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add tests/agent/test_cs_ops_ast.py
git commit -m "v9 A: AST proof that only validated arguments reach a DDE command" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A13: ledger.db gains cs_outbox and cs_runs, and Ledger.txn()

**Files:**
- Modify: `agent/gc_agent/ledger.py`
- Test: `tests/agent/test_cs_ledger.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_ledger.py`:

```python
import sqlite3

import pytest

from gc_agent.ledger import SCHEMA_VERSION, Ledger


def _tables(db):
    return {r[0] for r in sqlite3.connect(str(db)).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def test_new_tables_and_schema_version_unchanged(tmp_path):
    db = tmp_path / "ledger.db"
    Ledger(db).close()
    assert {"files", "kv", "cs_outbox", "cs_runs"} <= _tables(db)
    cols = [r[1] for r in sqlite3.connect(str(db)).execute("PRAGMA table_info(cs_runs)")]
    assert cols == ["id", "run_id", "seq_id", "data_file", "name", "vial", "method", "kind",
                    "inst_name", "phase", "offline", "aborted_by", "created_ts", "phase_ts",
                    "created_at", "updated_at"]
    assert SCHEMA_VERSION == 2


def test_a_v8_ledger_gains_the_tables_and_keeps_its_rows(tmp_path):
    db = tmp_path / "ledger.db"
    lg = Ledger(db)
    lg.add_queued("a", 1, 1, "s")
    lg.close()
    con = sqlite3.connect(str(db))
    con.execute("DROP TABLE cs_outbox")
    con.execute("DROP TABLE cs_runs")
    con.commit()
    con.close()
    lg2 = Ledger(db)
    assert lg2.known("a", 1, 1)
    assert {"cs_outbox", "cs_runs"} <= _tables(db)


def test_txn_commits_and_rolls_back(tmp_path):
    lg = Ledger(tmp_path / "l.db")
    with lg.txn() as db:
        db.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
    assert lg.get_kv("a") == "1"
    with pytest.raises(RuntimeError):
        with lg.txn() as db:
            db.execute("INSERT INTO kv (key, value) VALUES ('b', '2')")
            raise RuntimeError("boom")
    assert lg.get_kv("b") is None


def test_data_file_is_unique_ignoring_case(tmp_path):
    lg = Ledger(tmp_path / "l.db")
    row = (1, 1, "GC2_R000001", "n", 1, "A.M", "sample", "GC2", "go", 0, 1.0, 1.0, "t", "t")
    sql = ("INSERT INTO cs_runs (run_id, seq_id, data_file, name, vial, method, kind, inst_name,"
           " phase, offline, created_ts, phase_ts, created_at, updated_at)"
           " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
    with lg.txn() as db:
        db.execute(sql, row)
    with pytest.raises(sqlite3.IntegrityError):
        with lg.txn() as db:
            db.execute(sql, (2,) + row[1:2] + ("gc2_r000001",) + row[3:])
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ledger.py -q`
Expected: FAIL — `cs_outbox` missing from the tables, and `AttributeError: 'Ledger' object has no attribute 'txn'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/ledger.py`:

Add `import contextlib` to the imports. Replace the `_SCHEMA = (_FILES_TABLE % "files") + """ … """` assignment with:

```python
_SCHEMA = (_FILES_TABLE % "files") + """
CREATE INDEX IF NOT EXISTS files_state ON files (state, mtime_ns);
CREATE INDEX IF NOT EXISTS files_sha ON files (sha256);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS cs_outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT    NOT NULL CHECK (kind IN ('event', 'run', 'control', 'inventory')),
    path       TEXT    NOT NULL,
    body       TEXT    NOT NULL,
    seq        INTEGER,
    created_at TEXT    NOT NULL,
    tries      INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS cs_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     INTEGER NOT NULL,
    seq_id     INTEGER NOT NULL,
    data_file  TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name       TEXT    NOT NULL,
    vial       INTEGER NOT NULL,
    method     TEXT    NOT NULL,
    kind       TEXT    NOT NULL,
    inst_name  TEXT    NOT NULL,
    phase      TEXT    NOT NULL,
    offline    INTEGER NOT NULL DEFAULT 0,
    aborted_by TEXT,
    created_ts REAL    NOT NULL,
    phase_ts   REAL    NOT NULL,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS cs_runs_phase ON cs_runs (phase);
"""
```

Add this method to `Ledger`, after `_exec`:

```python
    @contextlib.contextmanager
    def txn(self):
        """The connection under the ledger's lock, inside one transaction
        (committed on success, rolled back on an exception). Used by the
        ChemStation outbox and runs."""
        with self._lock:
            with self._db:
                yield self._db
```

Add to the module docstring's last paragraph: `The ChemStation bridge's tables (cs_outbox, cs_runs) are created by the same CREATE ... IF NOT EXISTS script on every open, so an older ledger.db gains them and an older agent ignores them.`

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_ledger.py tests/agent/test_agent_ledger.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/ledger.py tests/agent/test_cs_ledger.py
git commit -m "v9 A: ledger.db cs_outbox and cs_runs tables, Ledger.txn" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A14: HubClient chemstation methods, and the fake hub's new routes and down switch

**Files:**
- Modify: `agent/gc_agent/client.py`, `tests/agent/fakehub.py`
- Test: `tests/agent/test_cs_client.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_client.py`:

```python
import socket
import time

import pytest

from fakehub import FakeHub
from gc_agent import client as client_mod
from gc_agent.client import HubClient, NetworkError

CS = "/api/agent/chemstation/"


def _c(hub, **kw):
    return HubClient(hub.url, hub.token, timeout=5, version="v9.0.0", **kw)


def test_every_cs_route_path_method_and_body(hub):
    c = _c(hub)
    assert c.cs_events([{"seq": 1}]).json == {"acked_seq": 1}
    assert c.cs_inventory(["A.M"]).json == {"count": 1}
    assert c.cs_control_wait(25).status == 204
    assert c.cs_control_report("csr_00ff", {"state": "done"}).json == {"ok": True}
    assert c.cs_next(5, {"restarted": True, "status": {}}).json["decision"] == "hold"
    assert c.cs_run_report(417, {"state": "started"}).json["ok"] is True
    got = [(r.method, r.path) for r in hub.requests]
    assert got == [("POST", CS + "events"), ("POST", CS + "inventory"),
                   ("GET", CS + "control?wait=25"), ("POST", CS + "control/csr_00ff"),
                   ("POST", CS + "sequences/5/next"), ("POST", CS + "runs/417")]
    assert all(r.header("Authorization") == "Bearer tok-123" for r in hub.requests)
    assert hub.cs_events == [{"seq": 1}] and hub.cs_inventories == [["A.M"]]
    assert hub.cs_control_reports == [("csr_00ff", {"state": "done"})]
    assert hub.cs_next_calls == [(5, {"restarted": True, "status": {}})]
    assert hub.cs_run_reports == [(417, {"state": "started"})]


def test_control_wait_is_clamped_and_hands_out_requests(hub):
    req = {"id": "csr_1", "op": "wake", "args": {}, "issued_by": "Ryan",
           "issued_at": "x", "expires_at": "y"}
    hub.cs_control_queue.append(req)
    r = _c(hub).cs_control_wait(99)
    assert r.status == 200 and r.json == {"request": req}
    assert hub.requests[-1].path == CS + "control?wait=25"


def test_timeouts():
    assert client_mod.NEXT_TIMEOUT == 10
    assert client_mod.CONTROL_READ_TIMEOUT == 35
    assert client_mod.CS_TIMEOUT == 15


def test_next_honours_its_timeout(hub):
    hub.cs_next_script.append((200, {"decision": "hold"}, 2.0))
    t0 = time.monotonic()
    with pytest.raises(NetworkError):
        _c(hub).cs_next(5, {}, timeout=0.5)
    assert time.monotonic() - t0 < 1.9


def test_cs_post_refuses_other_paths(hub):
    with pytest.raises(ValueError):
        _c(hub).cs_post("/api/ingest", {})


def test_ingest_carries_the_run_headers(hub):
    c = _c(hub)
    c.ingest("GC2_R000417.CDF", b"x", "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881", 0)
    assert hub.requests[-1].header("X-GC-Run") is None
    c.ingest("FID1A.CDF", b"y", "a1fce4363854ff888cff4b8e7875d600c2682390412a8cf79b37d0b11148b0fa", 0,
             run_id=417, run_folder="GC2_R000417.D")
    assert hub.requests[-1].header("X-GC-Run") == "417"
    assert hub.requests[-1].header("X-GC-Run-Folder") == "GC2_R000417.D"


def test_unreachable_classification(hub):
    from gc_agent.client import HubResponse
    assert client_mod.unreachable(HubResponse(502, b""))
    assert client_mod.unreachable(HubResponse(503, b"<html>", {"cf-ray": "1", "Content-Type": "text/html"}))
    assert client_mod.unreachable(HubResponse(403, b"<html>", {"cf-ray": "1", "Content-Type": "text/html"}))
    assert not client_mod.unreachable(HubResponse(401, b"{}"))
    assert not client_mod.unreachable(HubResponse(200, b"{}"))


def test_cs_post_tries_the_lan_address_when_the_hub_answers_5xx():
    hub, lan = FakeHub().start(), FakeHub().start()
    try:
        hub.go_down("502")
        c = HubClient(hub.url, hub.token, timeout=5, lan_url=lan.url)
        r = c.cs_next(5, {})
        assert r.status == 200 and len(lan.cs_next_calls) == 1
        lan.go_down("502")
        assert c.cs_next(5, {}).status == 502
        hub.come_back()
        lan.come_back()
        hub.raw_script.append((401, {}, b'{"error": "x"}'))
        assert c.cs_next(5, {}).status == 401                 # a 4xx never falls back
        assert len(lan.cs_next_calls) == 1
    finally:
        hub.stop()
        lan.stop()


def test_heartbeat_answer_carries_cs_fields(hub):
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": None}
    hub.cs_sequence = {"id": 5}
    j = _c(hub).heartbeat({}).json
    assert j["cs_config"] == hub.cs_config and j["cs_sequence"] == {"id": 5}


def test_legacy_v8_hub(hub):
    hub.legacy_v8 = True
    c = _c(hub)
    j = c.heartbeat({}).json
    assert "cs_config" not in j and "cs_sequence" not in j
    for call in (lambda: c.cs_next(5, {}), lambda: c.cs_events([]),
                 lambda: c.cs_control_wait(25), lambda: c.cs_run_report(1, {})):
        assert call().status == 401
    assert hub.cs_next_calls == []


def test_down_refused_and_back(hub):
    c = _c(hub)
    hub.go_down("refused")
    with pytest.raises(NetworkError):
        c.cs_next(5, {})
    hub.come_back()
    assert c.cs_next(5, {}).status == 200
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_client.py -q`
Expected: FAIL — `AttributeError: 'HubClient' object has no attribute 'cs_events'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/client.py`:

After `INGEST_TIMEOUT = 95` add:

```python
NEXT_TIMEOUT = 10            # POST .../sequences/<id>/next (spec §5)
CONTROL_WAIT_S = 25          # the long-poll's wait=, under Cloudflare's 100 s
CONTROL_READ_TIMEOUT = 35
CS_TIMEOUT = 15              # events, inventory, run and control reports
CS_PREFIX = "/api/agent/chemstation/"
```

After `is_cloudflare_block` add:

```python
def unreachable(resp):
    """The hub did not answer itself: any 5xx, or Cloudflare's block page.
    (A NetworkError, which includes a timeout, is unreachable too.)"""
    return resp.status >= 500 or bool(resp.cloudflare_blocked)
```

In `HubClient._request`, change the signature to `def _request(self, method, path, body=None, headers=None, timeout=None, lan_on_unavailable=False):` and insert, right after the `try: … except NetworkError …` block that sets `r` (before `if r.cloudflare_blocked and not self.cloudflare_blocked:`):

```python
        if (lan_on_unavailable and unreachable(r) and self.lan_url
                and self.lan_url != self.hub_url and not self.using_lan):
            try:
                r2 = self._once(self.lan_url, method, path, body, h, timeout)
            except NetworkError:
                r2 = None
            if r2 is not None:
                log.info("%s answered HTTP %d; the LAN address %s answered HTTP %d", self.hub_url,
                         r.status, self.lan_url, r2.status)
                r = r2
```

Replace `def ingest(self, filename, data, sha256, mtime_ts):` and its body with:

```python
    def ingest(self, filename, data, sha256, mtime_ts, run_id=None, run_folder=None):
        headers = {
            "X-GC-SHA256": sha256.lower(),
            "X-GC-Mtime": util.local_iso(mtime_ts),
            "X-GC-Filename": urllib.parse.quote(os.path.basename(filename)),
            "Content-Type": "application/octet-stream",
        }
        if run_id is not None:
            headers["X-GC-Run"] = "%d" % int(run_id)
            if run_folder:
                headers["X-GC-Run-Folder"] = urllib.parse.quote(run_folder)
        return self._request("POST", "/api/ingest", data, headers, timeout=INGEST_TIMEOUT)
```

Append to `HubClient`:

```python
    # ── the ChemStation bridge (master §5) ────────────────────────────────
    def cs_post(self, path, body, timeout=CS_TIMEOUT):
        """POST JSON to a chemstation route. A 5xx or a Cloudflare block from
        hub_url is tried once more on lan_url (spec D17: both addresses)."""
        if not path.startswith(CS_PREFIX):
            raise ValueError("not a chemstation route: %r" % (path,))
        return self._request("POST", path, json.dumps(body).encode("utf-8"),
                             {"Content-Type": "application/json"}, timeout=timeout,
                             lan_on_unavailable=True)

    def cs_events(self, events):
        return self.cs_post(CS_PREFIX + "events", {"events": list(events)})

    def cs_inventory(self, methods):
        return self.cs_post(CS_PREFIX + "inventory", {"methods": list(methods)})

    def cs_control_wait(self, wait=CONTROL_WAIT_S, timeout=CONTROL_READ_TIMEOUT):
        w = max(1, min(CONTROL_WAIT_S, int(wait)))
        return self._request("GET", CS_PREFIX + "control?wait=%d" % w, timeout=timeout)

    def cs_control_report(self, request_id, body):
        return self.cs_post(CS_PREFIX + "control/" + urllib.parse.quote(request_id, safe=""), body)

    def cs_next(self, seq_id, body, timeout=NEXT_TIMEOUT):
        return self.cs_post(CS_PREFIX + "sequences/%d/next" % int(seq_id), body, timeout=timeout)

    def cs_run_report(self, run_id, body):
        return self.cs_post(CS_PREFIX + "runs/%d" % int(run_id), body)
```

Replace the whole of `tests/agent/fakehub.py` with:

```python
"""A fake gc-hub implementing the §1 agent contract and the v9 chemstation
routes (master §5), for the agent's tests.

Runs a ThreadingHTTPServer on 127.0.0.1 in a daemon thread. Every request is
recorded (method, path, headers, body). Behaviour is scripted through plain
attributes so a test can make any route answer any status. ``legacy_v8``
answers like v8.3.0 (no cs fields in the heartbeat answer; 401 on the new
routes, as its sign-in gate does). ``go_down("refused" | "502")`` and
``come_back()`` take the hub away (spec D17 tests).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CSV_HEADER = [
    "Lab ID",
    "InjectionDateTime",
    "2887 IBP", "2887 T5", "2887 T10", "2887 T20", "2887 T30", "2887 T40",
    "2887 T50", "2887 T60", "2887 T70", "2887 T80", "2887 T90", "2887 T95", "2887 FBP",
    "D86 IBP", "D86 T5", "D86 T10", "D86 T20", "D86 T30", "D86 T40",
    "D86 T50", "D86 T60", "D86 T70", "D86 T80", "D86 T90", "D86 T95", "D86 FBP",
    "Best Fit", "Fit Score",
    "Source File",
]
CS = "/api/agent/chemstation/"
HOLD = {"decision": "hold", "reason": "nothing-to-run", "run": None, "item": None,
        "lease": [], "lease_expires_at": None}
RUN_STATE = {"started": "starting", "running": "running", "ended": "ended", "failed": "failed",
             "refused": "refused", "unknown": "unknown"}


class Recorded:
    def __init__(self, method, path, headers, body):
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body

    def header(self, name):
        for k, v in self.headers.items():
            if k.lower() == name.lower():
                return v
        return None

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class FakeHub:
    def __init__(self, token="tok-123"):
        self.token = token
        self.requests = []
        self.lock = threading.Lock()
        # ingest: list of (status, body-dict|bytes|None) consumed first; None
        # body means "use the default body for that status".
        self.ingest_script = []
        self.received = {}          # sha -> bytes
        self.next_sample_id = 1
        # heartbeat
        self.commands = []          # consumed one per heartbeat
        self.heartbeat_status = 200
        self.agent_package_sha256 = ""
        self.heartbeats = []
        # results
        self.results_header = list(CSV_HEADER)
        self.rows = []              # [{"seq": int, "line": str}]
        self.results_status = 200
        # package
        self.package_version = ""
        self.package_zip = b""
        self.package_sha_override = None
        # raw answers for ANY route, consumed first and before the token
        # check (what Cloudflare's edge does): (status, {header: value}, bytes)
        self.raw_script = []
        # v9 chemstation (master §5)
        self.legacy_v8 = False
        self.down_502 = False
        self.cs_config = None
        self.cs_sequence = None
        self.cs_events = []             # every event received, in order
        self.cs_events_script = []      # (status, body) consumed first
        self.cs_inventories = []
        self.cs_control_queue = []      # requests handed out by GET control, one per call
        self.cs_control_reports = []    # (request_id, body)
        self.cs_control_script = {}     # request_id -> [(status, body)] consumed first
        self.cs_next_calls = []         # (seq_id, body)
        self.cs_next_script = []        # (status, body dict|bytes, delay_s) consumed first
        self.cs_next_default = (200, dict(HOLD))
        self.cs_run_reports = []        # (run_id, body)
        self.cs_run_script = []         # (status, body) consumed first
        self.cs_control_idle_s = 0.05   # GET control waits this long before a 204
        self._server = None
        self._thread = None
        self._port = 0
        self._handler = None

    # ── lifecycle ────────────────────────────────────────────────────────
    def _make_handler(self):
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _send(self, status, obj, ctype="application/json", headers=None):
                data = obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    for k, v in (headers or {}).items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass                     # the client gave up (a timeout test)

            def _send_empty(self, status):
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _handle(self, method):
                body = self._body() if method == "POST" else b""
                u = urlparse(self.path)
                rec = Recorded(method, self.path, dict(self.headers.items()), body)
                with hub.lock:
                    hub.requests.append(rec)
                    raw = hub.raw_script.pop(0) if hub.raw_script else None
                if hub.down_502:
                    return self._send(502, b"<html><body>502 Bad Gateway</body></html>",
                                      "text/html", {"cf-ray": "8f00000000000000-LHR"})
                if raw is not None:
                    status, headers, data = raw
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                if hub.legacy_v8 and u.path.startswith(CS):
                    return self._send(401, {"error": "sign in required", "login_required": True})
                if self.headers.get("Authorization") != "Bearer " + hub.token:
                    return self._send(401, {"error": "bad token"})
                route = (method, u.path)
                if u.path.startswith(CS):
                    return hub._chemstation(self, method, u, rec)
                if route == ("POST", "/api/ingest"):
                    return hub._ingest(self, body)
                if route == ("POST", "/api/agent/heartbeat"):
                    return hub._heartbeat(self, rec)
                if route == ("GET", "/api/agent/results"):
                    return hub._results(self, parse_qs(u.query))
                if route == ("GET", "/api/agent/package"):
                    sha = hub.package_sha_override or hashlib.sha256(hub.package_zip).hexdigest()
                    return self._send(200, {"version": hub.package_version, "sha256": sha})
                if route == ("GET", "/api/agent/package.zip"):
                    return self._send(200, hub.package_zip, "application/zip")
                return self._send(404, {"error": "no route"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        return Handler

    def start(self, port=0):
        if self._handler is None:
            self._handler = self._make_handler()
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler)
        self._server.daemon_threads = True
        self._port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def go_down(self, mode="refused"):
        """'refused': close the listening socket (connection refused);
        '502': answer everything 502 with an HTML page (Cloudflare, hub gone)."""
        if mode == "502":
            self.down_502 = True
            return
        self.stop()

    def come_back(self):
        self.down_502 = False
        if self._server is None:
            self.start(port=self._port)

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self._port

    def by_path(self, path):
        with self.lock:
            return [r for r in self.requests if urlparse(r.path).path == path]

    # ── routes ───────────────────────────────────────────────────────────
    def _ingest(self, h, body):
        sha = hashlib.sha256(body).hexdigest()
        with self.lock:
            scripted = self.ingest_script.pop(0) if self.ingest_script else None
        if scripted is not None:
            status, obj = scripted
            if obj is None:
                obj = self._default_body(status, sha)
            if isinstance(obj, bytes):
                return h._send(status, obj, "text/html")
            if status in (200, 201, 202):
                with self.lock:
                    self.received.setdefault(sha, body)
            return h._send(status, obj)
        if h.headers.get("X-GC-SHA256") != sha:
            return h._send(400, {"error": "sha256 mismatch"})
        with self.lock:
            if sha in self.received:
                return h._send(200, {"sample_id": 1, "sha256": sha, "duplicate": True})
            self.received[sha] = body
            sid = self.next_sample_id
            self.next_sample_id += 1
        return h._send(201, {"sample_id": sid, "sha256": sha, "status": "queued"})

    def _default_body(self, status, sha):
        if status == 201:
            return {"sample_id": 7, "sha256": sha, "status": "queued"}
        if status == 200:
            return {"sample_id": 7, "sha256": sha, "duplicate": True}
        if status == 202:
            return {"sha256": sha, "conflict_id": 3}
        return {"error": "scripted %d" % status}

    def _heartbeat(self, h, rec):
        with self.lock:
            self.heartbeats.append(rec.json())
            cmd = self.commands.pop(0) if self.commands else None
        if self.heartbeat_status != 200:
            return h._send(self.heartbeat_status, {"error": "scripted"})
        answer = {"command": cmd, "agent_package_sha256": self.agent_package_sha256,
                  "server_time": "2026-09-28T12:00:00"}
        if not self.legacy_v8:
            answer["cs_config"] = self.cs_config
            answer["cs_sequence"] = self.cs_sequence
        return h._send(200, answer)

    def _results(self, h, q):
        if self.results_status != 200:
            return h._send(self.results_status, {"error": "scripted"})
        after = int(q.get("after", ["0"])[0])
        limit = int(q.get("limit", ["500"])[0])
        with self.lock:
            rows = [r for r in self.rows if r["seq"] > after]
        page = rows[:limit]
        return h._send(200, {"header": self.results_header, "rows": page,
                             "more": len(rows) > limit})

    def _chemstation(self, h, method, u, rec):
        p = u.path[len(CS):]
        try:
            body = rec.json() if method == "POST" and rec.body else None
        except ValueError:
            return h._send(400, {"error": "bad JSON"})
        if (method, p) == ("POST", "events"):
            with self.lock:
                scripted = self.cs_events_script.pop(0) if self.cs_events_script else None
                if scripted is None:
                    self.cs_events.extend(body.get("events") or [])
            if scripted is not None:
                return h._send(*scripted)
            seqs = [e.get("seq", 0) for e in body.get("events") or []]
            return h._send(200, {"acked_seq": max(seqs or [0])})
        if (method, p) == ("POST", "inventory"):
            with self.lock:
                self.cs_inventories.append(body.get("methods"))
            return h._send(200, {"count": len(body.get("methods") or [])})
        if (method, p) == ("GET", "control"):
            with self.lock:
                req = self.cs_control_queue.pop(0) if self.cs_control_queue else None
            if req is None:
                time.sleep(self.cs_control_idle_s)
                return h._send_empty(204)
            return h._send(200, {"request": req})
        m = re.fullmatch(r"control/([A-Za-z0-9_]+)", p)
        if method == "POST" and m:
            rid = m.group(1)
            with self.lock:
                self.cs_control_reports.append((rid, body))
                script = self.cs_control_script.get(rid) or []
                scripted = script.pop(0) if script else None
            if scripted is not None:
                return h._send(*scripted)
            return h._send(200, {"ok": True})
        m = re.fullmatch(r"sequences/(\d+)/next", p)
        if method == "POST" and m:
            with self.lock:
                self.cs_next_calls.append((int(m.group(1)), body))
                scripted = self.cs_next_script.pop(0) if self.cs_next_script else None
            if scripted is None:
                scripted = self.cs_next_default
            status, obj = scripted[0], scripted[1]
            if len(scripted) > 2 and scripted[2]:
                time.sleep(scripted[2])
            if isinstance(obj, bytes):
                return h._send(status, obj, "text/html")
            return h._send(status, obj)
        m = re.fullmatch(r"runs/(\d+)", p)
        if method == "POST" and m:
            with self.lock:
                self.cs_run_reports.append((int(m.group(1)), body))
                scripted = self.cs_run_script.pop(0) if self.cs_run_script else None
            if scripted is not None:
                return h._send(*scripted)
            return h._send(200, {"ok": True, "run_state": RUN_STATE.get((body or {}).get("state"),
                                                                         "starting")})
        return h._send(404, {"error": "no route"})
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_client.py tests/agent -q`
Expected: PASS (the whole existing agent suite still passes against the rewritten fake hub).

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/client.py tests/agent/fakehub.py tests/agent/test_cs_client.py
git commit -m "v9 A: HubClient chemstation routes, LAN retry on 5xx; fake hub routes and down switch" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A15: outbox.Outbox, queueing in order

**Files:**
- Create: `agent/gc_agent/chemstation/outbox.py`
- Test: `tests/agent/test_cs_outbox.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_outbox.py`:

```python
from gc_agent import util
from gc_agent.chemstation import outbox as ob
from gc_agent.ledger import Ledger


def _ob(tmp_path, clock):
    return ob.Outbox(Ledger(tmp_path / "ledger.db"), clock=clock)


def ev(at, kind="state", **kw):
    e = {"at": at, "kind": kind, "from": None, "to": None, "method": None, "data_file": None,
         "detail": None}
    e.update(kw)
    return e


def test_events_get_increasing_seq_that_survives_a_reopen(tmp_path, clock):
    o = _ob(tmp_path, clock)
    assert o.add_events([ev(clock(), to="RUN"), ev(clock(), "error", detail="x" * 300)]) == [1, 2]
    o.ledger.close()
    o2 = _ob(tmp_path, clock)
    assert o2.add_events([ev(clock())]) == [3]
    items = o2.items()
    assert [k for k, _p, _b in items] == ["event", "event", "event"]
    first = items[0][2]
    assert first == {"seq": 1, "at": util.local_iso(clock()), "kind": "state", "from": None,
                     "to": "RUN", "method": None, "data_file": None, "detail": None}
    assert len(items[1][2]["detail"]) == 200
    assert o2.ledger.get_kv("cs_event_seq") == "3"


def test_reports_keep_their_place_in_line(tmp_path, clock):
    o = _ob(tmp_path, clock)
    o.add_events([ev(1.0)])
    o.add_run_report(417, {"state": "started"})
    o.add_control_report("csr_ab", {"state": "done"})
    o.add_events([ev(2.0)])
    assert [(k, p) for k, p, _b in o.items()] == [
        ("event", "/api/agent/chemstation/events"),
        ("run", "/api/agent/chemstation/runs/417"),
        ("control", "/api/agent/chemstation/control/csr_ab"),
        ("event", "/api/agent/chemstation/events")]
    assert o.pending() == 4


def test_a_new_inventory_replaces_a_pending_one(tmp_path, clock):
    o = _ob(tmp_path, clock)
    o.add_inventory(["A.M"])
    o.add_inventory(["A.M", "B.M"])
    assert [(k, b) for k, _p, b in o.items()] == [("inventory", {"methods": ["A.M", "B.M"]})]


def test_events_are_capped_reports_never(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(ob, "MAX_EVENT_ROWS", 5)
    o = _ob(tmp_path, clock)
    o.add_run_report(1, {"state": "started"})
    o.add_events([ev(float(i)) for i in range(8)])
    kinds = [k for k, _p, _b in o.items()]
    assert kinds.count("event") == 5 and kinds.count("run") == 1
    assert [b["seq"] for k, _p, b in o.items() if k == "event"] == [4, 5, 6, 7, 8]


def test_adding_inside_a_callers_transaction(tmp_path, clock):
    o = _ob(tmp_path, clock)
    with o.ledger.txn() as db:
        o.add_run_report(9, {"state": "ended"}, db=db)
        o.add_events([ev(1.0)], db=db)
    assert o.pending() == 2
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_outbox.py -q`
Expected: FAIL — `ImportError: cannot import name 'outbox'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/outbox.py`:

```python
"""Durable reports (spec §4 outbox, master §5) and the runs the agent
started (cs_runs).

Outbox: events, run reports, control reports and the method inventory go
into ledger.db first and are sent oldest first (consecutive events in one
POST of at most 500). Answers: 2xx delivered; 409 dropped (a stale attempt,
or a control request cancelled or expired); 400, 404 and 413 dropped with an
error logged (the hub will never take it; its run stays unsettled there,
which holds the gate); 401, 403, 429, any 5xx, a timeout, a network error or
a Cloudflare block keep the item for a retry (5 s doubling to 300 s).
``on_try`` hears each attempt's class: "delivered", "unreachable" (network,
timeout, 5xx, Cloudflare block) or "answered" (any other status), which the
runner's offline lease needs (spec D17).

RunStore: one row per run started or held as a go, keyed by data_file: the
run in flight, and data_file -> run_id for X-GC-Run."""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse

from .. import util
from ..client import NetworkError, unreachable

log = logging.getLogger("gc_agent.chemstation.outbox")

PREFIX = "/api/agent/chemstation/"
EVENTS_PATH = PREFIX + "events"
INVENTORY_PATH = PREFIX + "inventory"
SEQ_KEY = "cs_event_seq"
EVENT_BATCH = 500
MAX_EVENT_ROWS = 10000
MAX_TEXT = 200
BACKOFF_START = 5
BACKOFF_MAX = 300
DROP_STATUSES = (400, 404, 409, 413)
EVENT_FIELDS = ("from", "to", "method", "data_file", "detail")


def _cap(v):
    return v[:MAX_TEXT] if isinstance(v, str) else v


def classify(resp):
    """'unreachable' (5xx, Cloudflare block), 'delivered' (2xx) or 'answered'."""
    if unreachable(resp):
        return "unreachable"
    if 200 <= resp.status < 300:
        return "delivered"
    return "answered"


class Outbox:
    def __init__(self, ledger, clock=time.time, on_try=None):
        self.ledger = ledger
        self.clock = clock
        self.on_try = on_try
        self.backoff = 0
        self.backoff_until = 0.0
        self.last_error = None

    # ── queueing ──────────────────────────────────────────────────────────
    def add_events(self, events, db=None):
        """Number *events* (``at`` in clock seconds) and queue them, in one
        transaction (the caller's *db*, or a new one). Returns their seqs."""
        if not events:
            return []
        if db is None:
            with self.ledger.txn() as conn:
                return self._add_events(conn, events)
        return self._add_events(db, events)

    def _add_events(self, db, events):
        now = util.local_iso(self.clock())
        row = db.execute("SELECT value FROM kv WHERE key=?", (SEQ_KEY,)).fetchone()
        try:
            seq = int(row[0]) if row else 0
        except ValueError:
            seq = 0
        seqs = []
        for e in events:
            seq += 1
            body = {"seq": seq, "at": util.local_iso(e["at"]), "kind": e["kind"]}
            for k in EVENT_FIELDS:
                body[k] = _cap(e.get(k))
            db.execute("INSERT INTO cs_outbox (kind, path, body, seq, created_at)"
                       " VALUES ('event', ?, ?, ?, ?)", (EVENTS_PATH, json.dumps(body), seq, now))
            seqs.append(seq)
        db.execute("INSERT INTO kv (key, value) VALUES (?, ?)"
                   " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (SEQ_KEY, str(seq)))
        n = db.execute("SELECT COUNT(*) FROM cs_outbox WHERE kind='event'").fetchone()[0]
        if n > MAX_EVENT_ROWS:
            db.execute("DELETE FROM cs_outbox WHERE id IN (SELECT id FROM cs_outbox"
                       " WHERE kind='event' ORDER BY id LIMIT ?)", (n - MAX_EVENT_ROWS,))
            log.warning("ChemStation outbox over %d events: dropped the %d oldest",
                        MAX_EVENT_ROWS, n - MAX_EVENT_ROWS)
        return seqs

    def add_run_report(self, run_id, body, db=None):
        self._add("run", PREFIX + "runs/%d" % int(run_id), body, db)

    def add_control_report(self, request_id, body, db=None):
        self._add("control", PREFIX + "control/" + urllib.parse.quote(request_id, safe=""),
                  body, db)

    def add_inventory(self, methods):
        with self.ledger.txn() as db:
            db.execute("DELETE FROM cs_outbox WHERE kind='inventory'")
            self._insert(db, "inventory", INVENTORY_PATH, {"methods": list(methods)})

    def _add(self, kind, path, body, db):
        if db is None:
            with self.ledger.txn() as conn:
                self._insert(conn, kind, path, body)
        else:
            self._insert(db, kind, path, body)

    def _insert(self, db, kind, path, body):
        db.execute("INSERT INTO cs_outbox (kind, path, body, created_at) VALUES (?, ?, ?, ?)",
                   (kind, path, json.dumps(body), util.local_iso(self.clock())))

    def pending(self):
        with self.ledger.txn() as db:
            return db.execute("SELECT COUNT(*) FROM cs_outbox").fetchone()[0]

    def items(self):
        """[(kind, path, body)] oldest first (tests, the tray)."""
        with self.ledger.txn() as db:
            rows = db.execute("SELECT kind, path, body FROM cs_outbox ORDER BY id").fetchall()
        return [(k, p, json.loads(b)) for k, p, b in rows]
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_outbox.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/outbox.py tests/agent/test_cs_outbox.py
git commit -m "v9 A: outbox queue on ledger.db (event seq, order, caps)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A16: outbox delivery rules

**Files:**
- Modify: `agent/gc_agent/chemstation/outbox.py`
- Test: `tests/agent/test_cs_outbox.py`

- [ ] **Step 1: Write the failing test** — append to `tests/agent/test_cs_outbox.py`:

```python
import pytest  # noqa: E402

from gc_agent.client import HubClient  # noqa: E402


def _client(hub):
    return HubClient(hub.url, hub.token, timeout=5)


def test_delivers_in_order_and_batches_events(tmp_path, clock, hub):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_events([ev(1.0), ev(2.0)])
    o.add_run_report(417, {"state": "started"})
    o.add_events([ev(3.0)])
    assert o.deliver(_client(hub)) == 0
    paths = [r.path for r in hub.requests]
    assert paths == ["/api/agent/chemstation/events", "/api/agent/chemstation/runs/417",
                     "/api/agent/chemstation/events"]
    assert [e["seq"] for e in hub.cs_events] == [1, 2, 3]
    assert tries == ["delivered"] * 3


def test_batches_are_at_most_500(tmp_path, clock, hub):
    o = _ob(tmp_path, clock)
    o.add_events([ev(float(i)) for i in range(1200)])
    while o.deliver(_client(hub)):
        pass
    assert [len(r.json()["events"]) for r in hub.requests] == [500, 500, 200]


@pytest.mark.parametrize("status,kept,cls", [
    (409, False, "answered"), (400, False, "answered"), (404, False, "answered"),
    (413, False, "answered"), (401, True, "answered"), (403, True, "answered"),
    (429, True, "answered"), (500, True, "unreachable"), (502, True, "unreachable"),
    (503, True, "unreachable"), (524, True, "unreachable")])
def test_answers(tmp_path, clock, hub, status, kept, cls):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(417, {"state": "ended"})
    o.add_run_report(418, {"state": "ended"})
    hub.cs_run_script.append((status, {"error": "stale attempt"}))
    left = o.deliver(_client(hub))
    assert tries[0] == cls
    if kept:
        assert left == 2 and o.backoff == 5 and len(hub.cs_run_reports) == 1
    else:
        assert left == 0 and [r for r, _b in hub.cs_run_reports] == [417, 418]


def test_network_error_keeps_and_backs_off(tmp_path, clock, hub):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(1, {"state": "ended"})
    hub.go_down("refused")
    c = _client(hub)
    assert o.deliver(c) == 1 and tries == ["unreachable"] and o.backoff == 5
    assert o.deliver(c) == 1 and tries == ["unreachable"]           # still backing off
    clock.advance(5)
    assert o.deliver(c) == 1 and o.backoff == 10
    clock.advance(10)
    hub.come_back()
    assert o.deliver(c) == 0 and o.backoff == 0 and tries[-1] == "delivered"


def test_cloudflare_block_is_unreachable(tmp_path, clock, hub):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(1, {"state": "ended"})
    hub.raw_script.append((403, {"cf-ray": "1-LHR", "Content-Type": "text/html"},
                           b"<html>blocked</html>"))
    assert o.deliver(_client(hub)) == 1 and tries == ["unreachable"]


def test_backoff_caps_at_300(tmp_path, clock, hub):
    o = _ob(tmp_path, clock)
    o.add_run_report(1, {"state": "ended"})
    hub.go_down("502")
    for _ in range(10):
        clock.advance(o.backoff)
        o.deliver(_client(hub))
    assert o.backoff == 300


def test_no_client_sends_nothing(tmp_path, clock):
    o = _ob(tmp_path, clock)
    o.add_run_report(1, {"state": "ended"})
    assert o.deliver(None) == 1
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_outbox.py -q`
Expected: FAIL — `AttributeError: 'Outbox' object has no attribute 'deliver'`.

- [ ] **Step 3: Implement** — append to the `Outbox` class in `agent/gc_agent/chemstation/outbox.py`:

```python
    # ── delivery ──────────────────────────────────────────────────────────
    def deliver(self, client, max_items=600):
        """Send queued items oldest first until none is left, one is kept for
        a retry, or *max_items* were tried. Returns how many are still queued."""
        if client is None:
            return self.pending()
        if self.backoff and self.clock() < self.backoff_until:
            return self.pending()
        tried = 0
        while tried < max_items:
            batch = self._head()
            if not batch:
                break
            kind, path = batch[0][1], batch[0][2]
            body = {"events": [b for _i, _k, _p, b in batch]} if kind == "event" else batch[0][3]
            tried += len(batch)
            try:
                r = client.cs_post(path, body)
            except NetworkError as exc:
                self._note("unreachable")
                self._keep(batch, "network error: %s" % exc)
                break
            cls = classify(r)
            self._note(cls)
            if cls == "delivered" or r.status in DROP_STATUSES:
                if cls != "delivered":
                    level = logging.WARNING if r.status == 409 else logging.ERROR
                    log.log(level, "dropped the %s item for %s: HTTP %d %s", kind, path, r.status,
                            r.error_text())
                self._delete(batch)
                self.backoff = 0
                self.backoff_until = 0.0
                self.last_error = None
                continue
            self._keep(batch, "HTTP %d: %s" % (r.status, r.error_text()))
            break
        return self.pending()

    def _note(self, cls):
        if self.on_try is not None:
            try:
                self.on_try(cls)
            except Exception:
                log.exception("outbox on_try failed")

    def _head(self):
        with self.ledger.txn() as db:
            first = db.execute("SELECT id, kind, path, body FROM cs_outbox ORDER BY id LIMIT 1"
                               ).fetchone()
            if first is None:
                return []
            if first[1] != "event":
                return [(first[0], first[1], first[2], json.loads(first[3]))]
            rows = db.execute("SELECT id, kind, path, body FROM cs_outbox WHERE id >= ?"
                              " ORDER BY id LIMIT ?", (first[0], EVENT_BATCH)).fetchall()
        out = []
        for i, k, p, b in rows:
            if k != "event":
                break
            out.append((i, k, p, json.loads(b)))
        return out

    def _keep(self, batch, why):
        with self.ledger.txn() as db:
            db.executemany("UPDATE cs_outbox SET tries=tries+1, last_error=? WHERE id=?",
                           [(why[:200], b[0]) for b in batch])
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        self.backoff_until = self.clock() + self.backoff
        if why != self.last_error:
            log.warning("the hub did not take the ChemStation reports (%s); retrying in %d s",
                        why, self.backoff)
        self.last_error = why

    def _delete(self, batch):
        with self.ledger.txn() as db:
            db.executemany("DELETE FROM cs_outbox WHERE id=?", [(b[0],) for b in batch])
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_outbox.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/outbox.py tests/agent/test_cs_outbox.py
git commit -m "v9 A: outbox delivery (drop 409/400/404, keep 5xx/401/network, backoff)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A17: RunStore, the run in flight and data_file → run_id

**Files:**
- Modify: `agent/gc_agent/chemstation/outbox.py`
- Test: `tests/agent/test_cs_runstore.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_runstore.py`:

```python
import os

import pytest

from gc_agent.chemstation.outbox import RunStore
from gc_agent.ledger import Ledger

RUN = {"id": 417, "vial": 13, "name": "40329", "kind": "sample", "method": "DIESEL.M",
       "data_file": "GC2_R000417", "instrument_name": "GC2"}


@pytest.fixture
def rs(tmp_path, clock):
    return RunStore(Ledger(tmp_path / "ledger.db"), clock=clock)


def test_begin_and_in_flight(rs, clock):
    assert rs.in_flight() is None
    rs.begin(RUN, seq_id=5)
    r = rs.in_flight()
    assert (r["run_id"], r["seq_id"], r["data_file"], r["phase"], r["offline"]) == \
        (417, 5, "GC2_R000417", "go", False)
    assert (r["name"], r["vial"], r["method"], r["kind"], r["inst_name"]) == \
        ("40329", 13, "DIESEL.M", "sample", "GC2")
    assert r["created_ts"] == clock() and r["aborted_by"] is None


def test_phases(rs, clock):
    rs.begin(RUN, seq_id=5, offline=True)
    clock.advance(3)
    rs.set_phase("GC2_R000417", "sent")
    r = rs.in_flight()
    assert r["phase"] == "sent" and r["phase_ts"] == clock() and r["offline"] is True
    rs.mark_aborted("GC2_R000417", "Ryan")
    assert rs.in_flight()["aborted_by"] == "Ryan"
    rs.set_phase("GC2_R000417", "ended")
    assert rs.in_flight() is None
    assert rs.known_data_file("gc2_r000417") is True and rs.known_data_file("GC2_R1") is False


def test_bad_phase_is_refused(rs):
    rs.begin(RUN, seq_id=5)
    with pytest.raises(ValueError):
        rs.set_phase("GC2_R000417", "done")


def test_run_for_cdf(rs, tmp_path):
    rs.begin(RUN, seq_id=5)
    d = tmp_path / "DATA"
    (d / "GC2_R000417.D").mkdir(parents=True)
    assert rs.run_for_cdf(str(d / "GC2_R000417.CDF")) == (417, None)
    assert rs.run_for_cdf(str(d / "gc2_r000417.cdf")) == (417, None)
    assert rs.run_for_cdf(str(d / "GC2_R000417.D" / "FID1A.CDF")) == (417, "GC2_R000417.D")
    assert rs.run_for_cdf(str(d / "OTHER.CDF")) is None
    assert rs.run_for_cdf(str(d / "X.D" / "FID1A.CDF")) is None


def test_prune_keeps_30_days_and_never_a_run_in_flight(rs, clock):
    rs.begin(RUN, seq_id=5)
    rs.set_phase("GC2_R000417", "ended")
    rs.begin(dict(RUN, id=418, data_file="GC2_R000418"), seq_id=5)
    clock.advance(31 * 86400)
    assert rs.prune() == 1
    assert rs.known_data_file("GC2_R000417") is False
    assert rs.in_flight()["run_id"] == 418
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runstore.py -q`
Expected: FAIL — `ImportError: cannot import name 'RunStore'`.

- [ ] **Step 3: Implement** — append to `agent/gc_agent/chemstation/outbox.py`:

```python
IN_FLIGHT = ("go", "loading", "sent", "started", "running")
DONE = ("ended", "failed", "refused", "unknown")
KEEP_DAYS = 30
_RUN_COLS = ("id", "run_id", "seq_id", "data_file", "name", "vial", "method", "kind",
             "inst_name", "phase", "offline", "aborted_by", "created_ts", "phase_ts")


class RunStore:
    """cs_runs: every run this agent held a go for or started. Phases:
    go (held, waiting for ready), loading, sent (run command sent), started
    (left STANDBY), running (RUN), then ended|failed|refused|unknown."""

    def __init__(self, ledger, clock=time.time):
        self.ledger = ledger
        self.clock = clock

    def begin(self, run, seq_id, offline=False):
        now = self.clock()
        stamp = util.local_iso(now)
        with self.ledger.txn() as db:
            db.execute("INSERT INTO cs_runs (run_id, seq_id, data_file, name, vial, method, kind,"
                       " inst_name, phase, offline, created_ts, phase_ts, created_at, updated_at)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'go', ?, ?, ?, ?, ?)",
                       (run["id"], seq_id, run["data_file"], run["name"], run["vial"],
                        run["method"], run["kind"], run["instrument_name"], 1 if offline else 0,
                        now, now, stamp, stamp))

    def in_flight(self):
        marks = ",".join("?" * len(IN_FLIGHT))
        with self.ledger.txn() as db:
            row = db.execute("SELECT %s FROM cs_runs WHERE phase IN (%s) ORDER BY id DESC LIMIT 1"
                             % (", ".join(_RUN_COLS), marks), IN_FLIGHT).fetchone()
        if row is None:
            return None
        d = dict(zip(_RUN_COLS, row))
        d["offline"] = bool(d["offline"])
        return d

    def set_phase(self, data_file, phase, db=None):
        if phase not in IN_FLIGHT + DONE:
            raise ValueError("bad phase %r" % (phase,))
        now = self.clock()
        args = (phase, now, util.local_iso(now), data_file)
        sql = "UPDATE cs_runs SET phase=?, phase_ts=?, updated_at=? WHERE data_file=?"
        if db is None:
            with self.ledger.txn() as conn:
                conn.execute(sql, args)
        else:
            db.execute(sql, args)

    def mark_aborted(self, data_file, by):
        with self.ledger.txn() as db:
            db.execute("UPDATE cs_runs SET aborted_by=? WHERE data_file=?",
                       (str(by)[:100], data_file))

    def known_data_file(self, data_file):
        with self.ledger.txn() as db:
            return db.execute("SELECT 1 FROM cs_runs WHERE data_file=?",
                              (data_file,)).fetchone() is not None

    def run_for_cdf(self, path):
        """(run_id, folder) when the CDF's stem is a run's data file (folder
        None), or it sits in ``<data_file>.D`` (folder = that name); else None."""
        stem = os.path.splitext(os.path.basename(path))[0]
        parent = os.path.basename(os.path.dirname(path))
        cands = [(stem, None)]
        if len(parent) > 2 and parent[-2:].lower() == ".d":
            cands.append((parent[:-2], parent))
        with self.ledger.txn() as db:
            for name, folder in cands:
                row = db.execute("SELECT run_id FROM cs_runs WHERE data_file=?",
                                 (name,)).fetchone()
                if row is not None:
                    return row[0], folder
        return None

    def prune(self):
        """Forget finished runs older than KEEP_DAYS. Returns how many."""
        cutoff = self.clock() - KEEP_DAYS * 86400
        marks = ",".join("?" * len(DONE))
        with self.ledger.txn() as db:
            return db.execute("DELETE FROM cs_runs WHERE phase IN (%s) AND created_ts < ?" % marks,
                              DONE + (cutoff,)).rowcount
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runstore.py tests/agent/test_cs_ops_ast.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/outbox.py tests/agent/test_cs_runstore.py
git commit -m "v9 A: RunStore (run in flight, data_file to run id)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A18: runner.parse_next and parse_lease (pure)

**Files:**
- Create: `agent/gc_agent/chemstation/runner.py`
- Test: `tests/agent/test_cs_runner_answers.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_runner_answers.py`:

```python
"""Only a 200 go whose run passes rules.py starts a vial (spec §5, master §5);
the lease is cut after its first qc run (spec D17)."""
import calendar
import json
import time

import pytest

from gc_agent.chemstation import runner as rn
from gc_agent.client import HubResponse

RUN = {"id": 417, "vial": 13, "name": "40329", "kind": "sample", "method": "DIESEL.M",
       "data_file": "GC2_R000417", "instrument_name": "GC2"}
NOW = 1_800_000_000.0


def R(status, obj):
    body = obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8")
    return HubResponse(status, body)


def GO(run=None, **top):
    d = {"decision": "go", "reason": "go", "run": dict(RUN) if run is None else run,
         "item": None, "lease": [], "lease_expires_at": None}
    d.update(top)
    return d


def bad_run(**over):
    r = dict(RUN)
    r.update(over)
    return r


def test_a_well_formed_go():
    d, run, why = rn.parse_next(R(200, GO()))
    assert (d, run, why) == ("go", RUN, None)


def test_hold_and_stop():
    assert rn.parse_next(R(200, {"decision": "hold", "reason": "waiting-qc", "run": None}))[:2] \
        == ("hold", None)
    assert rn.parse_next(R(200, {"decision": "hold", "reason": "x"}))[2] == "x"
    assert rn.parse_next(R(200, {"decision": "stop", "reason": "stopped"}))[:2] == ("stop", None)
    assert rn.parse_next(R(200, {"decision": "hold", "run": RUN}))[:2] == ("hold", None)


EXTRA = dict(RUN, extra=1)
MISSING = {k: v for k, v in RUN.items() if k != "vial"}


@pytest.mark.parametrize("resp", [
    R(401, {"error": "sign in"}), R(404, {"error": "no"}), R(409, {"error": "x"}),
    R(500, {"error": "x"}), R(502, b"<html>bad gateway</html>"), R(201, GO()),
    R(200, b"<html>not json</html>"), R(200, b""), R(200, [GO()]), R(200, "go"),
    R(200, {"decision": "GO", "run": RUN}), R(200, {"decision": ["go"], "run": RUN}),
    R(200, {"run": RUN}), R(200, dict(GO(), run=None)),
    R(200, GO(run=EXTRA)), R(200, GO(run=MISSING)), R(200, GO(run=[RUN])),
    R(200, GO(run=bad_run(id=0))), R(200, GO(run=bad_run(id=True))),
    R(200, GO(run=bad_run(id="417"))), R(200, GO(run=bad_run(vial=0))),
    R(200, GO(run=bad_run(vial=151))), R(200, GO(run=bad_run(vial="13"))),
    R(200, GO(run=bad_run(name='a"b'))), R(200, GO(run=bad_run(name=""))),
    R(200, GO(run=bad_run(kind="customer"))), R(200, GO(run=bad_run(kind=None))),
    R(200, GO(run=bad_run(method="x.m"))), R(200, GO(run=bad_run(data_file="a b"))),
    R(200, GO(run=bad_run(instrument_name=""))), R(200, GO(run=bad_run(instrument_name=" "))),
    R(200, GO(run=bad_run(instrument_name="x" * 201))),
    R(200, GO(run=bad_run(instrument_name="GC\n2"))), R(200, GO(run=bad_run(instrument_name=5))),
])
def test_everything_else_is_bad(resp):
    d, run, why = rn.parse_next(resp)
    assert d == "bad" and run is None and why


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def L(i, kind="sample"):
    return dict(RUN, id=417 + i, vial=13 + i, name="S%d" % i, kind=kind,
                data_file="GC2_R%06d" % (417 + i))


def lease_answer(runs, expires=None):
    return GO(lease=runs, lease_expires_at=iso(NOW + 3600) if expires is None else expires)


def test_lease_is_cut_after_its_first_qc():
    runs, exp = rn.parse_lease(lease_answer([L(1), L(2, "blank"), L(3, "qc"), L(4), L(5, "qc")]),
                               RUN, NOW)
    assert [r["id"] for r in runs] == [418, 419, 420] and exp == NOW + 3600


def test_lease_without_a_qc_is_kept_as_sent():
    runs, _exp = rn.parse_lease(lease_answer([L(1), L(2)]), RUN, NOW)
    assert [r["id"] for r in runs] == [418, 419]


@pytest.mark.parametrize("answer,go_run", [
    (lease_answer([L(1)]), dict(RUN, kind="qc")),
    (lease_answer([L(1), dict(L(2), vial=0)]), RUN),
    (lease_answer([L(1), dict(L(2), extra=1)]), RUN),
    (lease_answer([L(1), L(1)]), RUN),
    (lease_answer([dict(L(1), data_file="gc2_r000417")]), RUN),
    (lease_answer([dict(L(1), id=417)]), RUN),
    (lease_answer([L(i) for i in range(1, 52)]), RUN),
    (dict(lease_answer([L(1)]), lease_expires_at=None), RUN),
    (lease_answer([L(1)], expires="tomorrow"), RUN),
    (lease_answer([L(1)], expires=iso(NOW - 1)), RUN),
    (lease_answer([L(1)], expires="2027-01-15T08:00:00-05:00"), RUN),
    (GO(lease="x", lease_expires_at=iso(NOW + 60)), RUN),
    (GO(), RUN),
    ({"decision": "go", "run": RUN}, RUN),
])
def test_no_lease(answer, go_run):
    assert rn.parse_lease(answer, go_run, NOW) == ([], None)


def test_lease_expiry_is_capped_at_12_hours():
    _runs, exp = rn.parse_lease(lease_answer([L(1)], expires="2099-01-01T00:00:00Z"), RUN, NOW)
    assert exp == NOW + 12 * 3600


@pytest.mark.parametrize("s,ok", [("2027-01-15T08:00:00Z", True), ("2027-01-15T08:00:00", True),
                                  ("2027-01-15T08:00:00+00:00", True),
                                  ("2027-01-15T08:00:00.123Z", True),
                                  ("2027-01-15T08:00:00+0000", True),
                                  ("2027-13-15T08:00:00Z", False), ("2027-01-15 08:00:00", False),
                                  ("2027-01-15T08:00:00+01:00", False), (None, False), (5, False)])
def test_parse_utc(s, ok):
    got = rn.parse_utc(s)
    if ok:
        assert got == calendar.timegm((2027, 1, 15, 8, 0, 0, 0, 0, 0))
    else:
        assert got is None
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_answers.py -q`
Expected: FAIL — `ImportError: cannot import name 'runner'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/runner.py`:

```python
"""The vial runner (spec §5, D17): asks the hub for the next vial and starts
exactly the run a well-formed go names, one at a time. It keeps no queue:
only the run it is starting or watching (cs_runs, so a restart knows it)
and, for when the hub is unreachable, the newest lease.

Only an HTTP 200 go whose run passes check_run starts a vial (parse_next);
every other answer starts nothing."""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
import time

from .. import util
from ..client import NetworkError, unreachable
from . import ops, rules
from .poller import ERROR_STATES, event, is_idle
from .transport import DdeError

log = logging.getLogger("gc_agent.chemstation.runner")

RUN_KEYS = frozenset(("id", "vial", "name", "kind", "method", "data_file", "instrument_name"))
RUN_KINDS = ("sample", "test", "qc", "blank", "cal")
DECISIONS = ("go", "hold", "stop")
HOLD_ASK_S = 5
BACKOFF_START = 5
BACKOFF_MAX = 60
STUCK_MINUTES = 10
NEXT_TIMEOUT = 10
LEASE_MAX = 50
LEASE_HOURS = 12
LEASE_WAIT_S = 120
LEASE_KEY = "cs_lease"
OWNS = ("sent", "started", "running")
HOLDS = ("go", "loading")
_UTC_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]00:?00)?")


def check_run(run):
    """None when *run* is a well-formed run (master §5), else why not."""
    if not isinstance(run, dict):
        return "not an object"
    if set(run) != RUN_KEYS:
        return "keys %s" % ",".join(sorted(str(k) for k in run))[:200]
    rid = run["id"]
    if not isinstance(rid, int) or isinstance(rid, bool) or rid <= 0:
        return "bad id"
    if not rules.valid_vial(run["vial"], rules.TRAY_MAX):
        return "bad vial"
    if not rules.valid_sample_name(run["name"]):
        return "bad name"
    if not isinstance(run["kind"], str) or run["kind"] not in RUN_KINDS:
        return "bad kind"
    if not rules.valid_method(run["method"]):
        return "bad method"
    if not rules.valid_data_file(run["data_file"]):
        return "bad data file"
    inst = run["instrument_name"]
    if (not isinstance(inst, str) or not inst.strip() or len(inst) > 200
            or any(ord(c) < 32 for c in inst)):
        return "bad instrument name"
    return None


def parse_next(resp):
    """(decision, run, why). ('go', run, None) only for an HTTP 200 go whose
    run passes check_run; ('hold' | 'stop', None, reason) for a 200 hold or
    stop; ('bad', None, why) for everything else."""
    if resp.status != 200:
        return "bad", None, "HTTP %d" % resp.status
    j = resp.json
    if not isinstance(j, dict):
        return "bad", None, "not a JSON object"
    d = j.get("decision")
    if not isinstance(d, str) or d not in DECISIONS:
        return "bad", None, ("decision %r" % (d,))[:100]
    if d != "go":
        reason = j.get("reason")
        return d, None, reason[:100] if isinstance(reason, str) else d
    why = check_run(j.get("run"))
    if why:
        return "bad", None, "go with a bad run: %s" % why
    return "go", dict(j["run"]), None


def parse_utc(s):
    """Epoch seconds of a UTC ISO time ('Z', '+00:00', '+0000' or no zone), else None."""
    if not isinstance(s, str):
        return None
    m = _UTC_RE.fullmatch(s.strip())
    if not m:
        return None
    try:
        return float(calendar.timegm(tuple(int(m.group(i)) for i in range(1, 7)) + (0, 0, 0)))
    except (ValueError, OverflowError):
        return None


def parse_lease(j, go_run, now):
    """(runs, expires_ts): the runs the agent may start on its own while the
    hub is unreachable (spec D17), well formed, in order, cut after the first
    qc run. ([], None) when the go run is a qc run, or the lease is missing,
    malformed, a duplicate, over 50 runs, or without a future
    lease_expires_at. The expiry is capped at now + 12 h."""
    lease = j.get("lease") if isinstance(j, dict) else None
    if not lease:
        return [], None
    if not isinstance(lease, list) or len(lease) > LEASE_MAX:
        log.warning("ignoring a malformed lease")
        return [], None
    if go_run["kind"] == "qc":
        return [], None
    exp = parse_utc(j.get("lease_expires_at"))
    if exp is None:
        log.warning("ignoring a lease without a valid lease_expires_at")
        return [], None
    exp = min(exp, now + LEASE_HOURS * 3600)
    if exp <= now:
        return [], None
    ids = {go_run["id"]}
    files = {go_run["data_file"].casefold()}
    out = []
    for run in lease:
        why = check_run(run)
        if why is None and (run["id"] in ids or run["data_file"].casefold() in files):
            why = "a repeated run"
        if why:
            log.warning("ignoring the lease: %s", why)
            return [], None
        ids.add(run["id"])
        files.add(run["data_file"].casefold())
        out.append(dict(run))
        if run["kind"] == "qc":
            break
    return out, exp
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_answers.py tests/agent/test_agent_compat.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/runner.py tests/agent/test_cs_runner_answers.py
git commit -m "v9 A: runner.parse_next and parse_lease (only a well-formed go starts)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A19: Runner, when and how it asks /next

**Files:**
- Modify: `agent/gc_agent/chemstation/runner.py`, `tests/agent/cs_kit.py`
- Test: `tests/agent/test_cs_runner.py`

- [ ] **Step 1: Write the failing test** — append to `tests/agent/cs_kit.py`:

```python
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
```

`tests/agent/test_cs_runner.py`:

```python
"""The vial runner (spec §5): when it asks, and that only a well-formed go
starts anything."""
import pytest

from cs_kit import HOLD, Kit, go
from gc_agent.chemstation.runner import HOLD_ASK_S


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    return Kit(tmp_path, hub, clock, cs)


def test_asks_nothing_without_a_sequence(kit, hub):
    kit.step(3, dt=5)
    assert hub.cs_next_calls == []


def test_asks_with_restarted_and_the_status_block(kit, hub, clock):
    kit.runner.set_sequence(5)
    kit.step()
    assert len(hub.cs_next_calls) == 1
    seq, body = hub.cs_next_calls[0]
    assert seq == 5 and body == {"restarted": True, "status": kit.block()}
    clock.advance(HOLD_ASK_S)
    kit.step()
    assert hub.cs_next_calls[1][1]["restarted"] is False


def test_hold_asks_again_every_5_seconds(kit, hub, clock):
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(4.9)
    kit.step()
    assert len(hub.cs_next_calls) == 1
    clock.advance(0.1)
    kit.step()
    assert len(hub.cs_next_calls) == 2


def test_restarted_stays_true_until_a_200(kit, hub, clock):
    hub.cs_next_script = [(500, {"error": "x"}), (404, {"error": "x"})]
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(5)
    kit.step()
    clock.advance(10)
    kit.step()
    assert [b["restarted"] for _s, b in hub.cs_next_calls] == [True, True, True]
    clock.advance(HOLD_ASK_S)
    kit.step()
    assert hub.cs_next_calls[-1][1]["restarted"] is False


def test_errors_back_off_5_s_doubling_to_60(kit, hub, clock):
    hub.cs_next_default = (500, {"error": "down"})
    kit.runner.set_sequence(5)
    times = []
    for _ in range(300):
        n = len(hub.cs_next_calls)
        kit.step()
        if len(hub.cs_next_calls) > n:
            times.append(clock())
        clock.advance(1)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert gaps[:6] == [5, 10, 20, 40, 60, 60]


def test_stop_ends_asking_until_another_sequence_or_a_wake(kit, hub, clock):
    hub.cs_next_script = [(200, {"decision": "stop", "reason": "stopped", "run": None})]
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(60)
    kit.step()
    kit.runner.set_sequence(5)
    kit.step()
    assert len(hub.cs_next_calls) == 1
    kit.runner.wake()
    kit.step()
    assert len(hub.cs_next_calls) == 2
    kit.runner.set_sequence(6)
    kit.step()
    assert hub.cs_next_calls[-1][0] == 6


def test_no_sequence_any_more_stops_asking(kit, hub, clock):
    kit.runner.set_sequence(5)
    kit.step()
    kit.runner.set_sequence(None)
    clock.advance(60)
    kit.step()
    assert len(hub.cs_next_calls) == 1


def test_the_outbox_goes_first(kit, hub, clock):
    kit.outbox.add_run_report(400, {"state": "ended"})
    hub.cs_run_script = [(503, {"error": "busy"})]
    kit.runner.set_sequence(5)
    kit.step()
    assert hub.cs_next_calls == [] and kit.outbox.pending() == 1
    clock.advance(5)
    kit.step()
    assert kit.outbox.pending() == 0 and len(hub.cs_next_calls) == 1
    assert [r.path.rsplit("/", 1)[-1] for r in hub.requests] == ["400", "400", "next"]


GOOD = go()
NON_GO = {
    "hold": (200, HOLD),
    "stop": (200, {"decision": "stop", "reason": "stopped", "run": None}),
    "401": (401, {"error": "sign in"}),
    "404": (404, {"error": "no such sequence"}),
    "409": (409, {"error": "x"}),
    "500": (500, {"error": "x"}),
    "timeout": (200, GOOD, 3.0),
    "malformed": (200, b"{not json"),
    "bad-vial": (200, go(vial=0)),
    "bad-name": (200, go(name='40329"; Print "x')),
    "bad-method": (200, go(method="DIESEL")),
    "bad-data-file": (200, go(data_file="GC2 R1")),
    "extra-field": (200, dict(GOOD, run=dict(GOOD["run"], extra=1))),
    "run-null": (200, dict(GOOD, run=None)),
    "bad-kind": (200, go(kind="customer")),
    "bad-instrument": (200, go(inst="")),
}


@pytest.mark.parametrize("name", sorted(NON_GO))
def test_every_non_go_answer_starts_nothing(kit, hub, clock, cs, name):
    hub.cs_next_script = [NON_GO[name]]
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(1)
    kit.step()
    assert len(hub.cs_next_calls) >= 1
    assert kit.runs.in_flight() is None and cs.executed == []


def test_a_go_records_the_run_and_asking_stops(kit, hub, clock, cs):
    cs.force = ("NOTREADY", 0)                       # hold the go: the oven is cooling
    hub.cs_next_script = [(200, go())]
    kit.runner.set_sequence(5)
    kit.step()
    r = kit.runs.in_flight()
    assert (r["run_id"], r["phase"], r["data_file"], r["offline"]) == \
        (417, "go", "GC2_R000417", False)
    assert kit.runner.busy() and kit.runner.holds_go() and not kit.runner.owns_run()
    assert kit.runner.run_block() == {"id": 417, "state": "starting"}
    for _ in range(5):
        clock.advance(5)
        kit.step()
    assert len(hub.cs_next_calls) == 1


def test_a_reused_data_file_starts_nothing(kit, hub):
    kit.runs.begin(go()["run"], seq_id=5)
    kit.runs.set_phase("GC2_R000417", "ended")
    hub.cs_next_script = [(200, go())]
    kit.runner.set_sequence(5)
    kit.step()
    assert kit.runs.in_flight() is None and kit.runner.backoff == 5


def test_stuck_minutes_from_the_hub_are_bounded(kit):
    r = kit.runner
    for value, want in ((15, 15), (1, 10), (121, 10), (True, 10), ("12", 10), (None, 10),
                        (2, 2), (120, 120)):
        r.set_stuck_minutes(value)
        assert r.stuck_minutes == want
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner.py -q`
Expected: FAIL — `ImportError: cannot import name 'Runner'`.

- [ ] **Step 3: Implement** — append to `agent/gc_agent/chemstation/runner.py`:

```python
class Runner:
    """Asks /next and starts the run a go names (spec §5). One per bridge;
    every method runs on the bridge thread.

    When it asks: the heartbeat named an active sequence (set_sequence) or
    a wake arrived (wake), no run is held or in flight, and every queued
    outbox item was delivered first. Again every 5 s while the answer is
    hold; after an error or a bad answer, 5 s doubling to 60 s. stop ends
    the asking until the heartbeat names another sequence or a wake comes."""

    def __init__(self, outbox, runs, client_fn, transport_fn, consent_fn, block_fn,
                 busy_for_fn=None, clock=time.time, next_timeout=NEXT_TIMEOUT):
        self.outbox = outbox
        self.runs = runs
        self.ledger = runs.ledger
        self.client_fn = client_fn
        self.transport_fn = transport_fn
        self.consent_fn = consent_fn
        self.block_fn = block_fn
        self.busy_for_fn = busy_for_fn or (lambda: 0.0)
        self.clock = clock
        self.next_timeout = next_timeout
        self.stuck_minutes = STUCK_MINUTES
        self.seq_id = None
        self.stopped_seq = None
        self.restarted = True
        self.next_ask = 0.0
        self.backoff = 0
        self.last_answer = None
        self.orphan = False
        self._recovered = False
        self._silent_since = None
        self._acq = None
        self._acq_since = None
        self._stuck_raised = None

    # ── from the heartbeat, the executor and the bridge ──────────────────
    def set_sequence(self, seq_id):
        """The heartbeat answer's cs_sequence id (None: no active sequence)."""
        if seq_id == self.seq_id:
            return
        self.seq_id = seq_id
        self.next_ask = 0.0
        self.backoff = 0
        if seq_id is None:
            self.stopped_seq = None

    def set_stuck_minutes(self, minutes):
        ok = isinstance(minutes, int) and not isinstance(minutes, bool) and 2 <= minutes <= 120
        self.stuck_minutes = minutes if ok else STUCK_MINUTES

    def wake(self):
        """A wake request: ask at once (even after a stop)."""
        self.stopped_seq = None
        self.next_ask = 0.0
        self.backoff = 0

    def busy(self):
        return self.runs.in_flight() is not None

    def owns_run(self):
        r = self.runs.in_flight()
        return self.orphan or (r is not None and r["phase"] in OWNS)

    def holds_go(self):
        r = self.runs.in_flight()
        return r is not None and r["phase"] in HOLDS

    def run_block(self):
        r = self.runs.in_flight()
        if r is None:
            return None
        return {"id": r["run_id"], "state": "running" if r["phase"] == "running" else "starting"}

    # ── one pass ──────────────────────────────────────────────────────────
    def step(self, st):
        """One pass with the latest status read (None: ChemStation silent)."""
        now = self.clock()
        r = self.runs.in_flight()
        if r is None:
            self._maybe_ask(now)
            r = self.runs.in_flight()
            if r is None:
                return
        self._watch(r, st, now)

    def _maybe_ask(self, now):
        if self.seq_id is None or self.seq_id == self.stopped_seq:
            return
        if now < self.next_ask:
            return
        client = self.client_fn()
        if client is None:
            return
        if self.outbox.deliver(client) > 0:
            return
        seq = self.seq_id
        body = {"restarted": self.restarted, "status": self.block_fn()}
        try:
            resp = client.cs_next(seq, body, timeout=self.next_timeout)
        except NetworkError as exc:
            self._back_off(now, "network error: %s" % exc)
            return
        if resp.status == 200:
            self.restarted = False
        decision, run, why = parse_next(resp)
        self.last_answer = (decision, why)
        if decision == "go":
            if self._accept(seq, run):
                self.backoff = 0
            else:
                self._back_off(now, "the hub named a data file this PC already used")
            return
        if decision == "hold":
            self.backoff = 0
            self.next_ask = now + HOLD_ASK_S
        elif decision == "stop":
            self.backoff = 0
            self.stopped_seq = seq
            log.info("the hub said stop for sequence %d (%s)", seq, why)
        else:
            log.warning("sequence %d: starting nothing (%s)", seq, why)
            self._back_off(now, why)

    def _back_off(self, now, why):
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        self.next_ask = now + self.backoff
        log.info("asking the hub again in %d s (%s)", self.backoff, why)

    def _accept(self, seq, run, offline=False):
        if self.runs.known_data_file(run["data_file"]):
            log.error("the hub named data file %s, which this PC already used; starting nothing",
                      run["data_file"])
            return False
        self.runs.begin(run, seq, offline=offline)
        log.info("%s: run %d, vial %d, %s, %s -> %s", "lease" if offline else "go", run["id"],
                 run["vial"], run["kind"], run["method"], run["data_file"])
        return True

    def _watch(self, r, st, now):
        """This task only keeps the run it was given; Task A20 starts it."""
        return None
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/runner.py tests/agent/cs_kit.py tests/agent/test_cs_runner.py
git commit -m "v9 A: Runner asks /next (hold 5 s, stop, wake, backoff, outbox first)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A20: Runner starts a go and follows it to the end

**Files:**
- Modify: `agent/gc_agent/chemstation/runner.py`
- Test: `tests/agent/test_cs_runner_go.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_runner_go.py`:

```python
"""On go (spec §5): interlocks (wait vs refuse), load the method when it
differs, run-vial, then started / running / ended through the outbox."""
import pytest

from cs_kit import Kit, go
from gc_agent.chemstation import ops

LOAD_GAS = 'LoadMethod _MethPath$, "GASOLINE.M"'
RUN3 = ['_SAMPLE$ = "40329"', "TESTVIAL = 13", 'RunMethod _DataPath$,, "GC2_R000417"']


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    return k


def test_a_whole_run(kit, hub, clock, cs):
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert cs.executed_commands() == RUN3
    assert kit.runs.in_flight()["phase"] == "sent"
    assert kit.run_until(lambda: kit.runner.run_block() == {"id": 417, "state": "running"})
    assert kit.runner.owns_run()
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                        # delivers, then asks for the next vial
    assert kit.reports() == [(417, "started"), (417, "running"), (417, "ended")]
    ended = hub.cs_run_reports[-1][1]
    assert ended["data_file"] == "GC2_R000417" and ended["error"] is None
    assert ended["offline"] is False and ended["status_after"]["bridge"] == "ok"
    assert len(hub.cs_next_calls) == 2
    assert kit.status["acq_status"] == "NOTREADY"     # ended during the cooldown (contract note 5)


def test_loads_the_method_first_when_it_differs(kit, hub, cs):
    hub.cs_next_script = [(200, go(method="GASOLINE.M"))]
    kit.step()
    assert cs.executed_commands() == [LOAD_GAS] + RUN3


def test_waits_through_the_cooldown_then_starts(kit, hub, clock, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    kit.step(12, dt=25)                                # 5 minutes of cooldown
    assert cs.executed == [] and kit.runner.holds_go()
    cs.force = None
    kit.step()
    assert cs.executed_commands() == RUN3


def test_not_ready_for_stuck_minutes_refuses_and_raises_stuck(kit, hub, clock, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    kit.step()
    clock.advance(599)
    kit.step()
    assert kit.runner.busy()
    clock.advance(1)
    kit.step()
    assert kit.runs.in_flight() is None and cs.executed == []
    kit.step()
    assert kit.reports() == [(417, "refused")]
    assert hub.cs_run_reports[0][1]["error"].startswith("not ready for 10 min")
    assert [e["kind"] for e in hub.cs_events] == ["stuck"]
    assert hub.cs_events[0]["detail"].startswith("vial 13 waited 10 min to start")


@pytest.mark.parametrize("setup,why", [
    (lambda k: setattr(k.cs, "sequence_on", 1), "sequence is running"),
    (lambda k: setattr(k.cs, "force", ("RUN", 1)), "a method is running"),
    (lambda k: setattr(k.cs, "inst_name", "GC1"), "instrument is 'GC1'"),
    (lambda k: setattr(k.cs, "force", ("ERROR", 0)), "ChemStation is in ERROR"),
    (lambda k: setattr(k, "consent", False), "remote control is off"),
])
def test_faults_refuse_and_send_nothing(kit, hub, cs, setup, why):
    setup(kit)
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step()
    assert cs.executed == []
    assert kit.reports() == [(417, "refused")] and why in hub.cs_run_reports[0][1]["error"]


def test_instrument_name_is_compared_trimmed_and_casefolded(kit, hub, cs):
    cs.inst_name = " gc 2 "
    hub.cs_next_script = [(200, go(inst="GC 2"))]
    kit.step()
    assert cs.executed_commands() == RUN3


def test_phase0_refuses_the_go_before_anything(tmp_path, hub, clock, cs):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    hub.cs_next_script = [(200, go(method="GASOLINE.M"))]
    k.step()
    k.step()
    assert cs.executed == []
    assert k.reports() == [(417, "refused")] and hub.cs_run_reports[0][1]["error"] == ops.PHASE0


def test_cancel_pending_while_held(kit, hub, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert kit.runner.cancel_pending("Ryan") is True
    assert kit.runner.cancel_pending("Ryan") is False
    kit.step()
    assert cs.executed == [] and kit.reports() == [(417, "refused")]
    assert hub.cs_run_reports[0][1]["error"] == "aborted before it started (Ryan)"
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_go.py -q`
Expected: FAIL — nothing is executed (`_watch` keeps the run only), and `AttributeError: 'Runner' object has no attribute 'cancel_pending'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/chemstation/runner.py`, replace the whole `_watch` method (from `def _watch(self, r, st, now):` through `return None`) with:

```python
    def _watch(self, r, st, now):
        ph = r["phase"]
        if ph in HOLDS:
            return self._start(r, st, now)
        if st is None:
            return None
        acq = st.get("acq_status")
        if ph == "sent":
            if acq in ("RUN", "POSTRUN"):
                return self._phase(r, "running", report="running")
            if ops.run_started(st):
                return self._phase(r, "started")
            return None
        if ph == "started":
            if acq in ("RUN", "POSTRUN"):
                return self._phase(r, "running", report="running")
            return None
        if is_idle(st):
            return self._finish(r, "ended")
        return None

    # ── starting a held go ────────────────────────────────────────────────
    def _start(self, r, st, now):
        if not ops.supported("run-vial"):
            return self._finish(r, "refused", ops.PHASE0)
        waited = now - r["created_ts"]
        limit = self.stuck_minutes * 60
        if st is None:
            if waited >= limit:
                return self._give_up(r, now, None, "ChemStation did not answer")
            return None
        consent = bool(self.consent_fn())
        verdict, reason = ops.interlock(st, consent, expected_inst=r["inst_name"],
                                        busy_for_s=self.busy_for_fn())
        if verdict == ops.REFUSE:
            return self._finish(r, "refused", reason)
        if verdict == ops.WAIT:
            if waited >= limit:
                return self._give_up(r, now, st.get("acq_status"), reason)
            return None
        t = self.transport_fn()
        if t is None:
            return None
        try:
            if (st.get("method") or "").casefold() != r["method"].casefold():
                self._phase(r, "loading")
                ops.load_method(t, r["method"], consent)
            ops.run_vial(t, r["name"], r["vial"], r["data_file"], consent, r["inst_name"],
                         busy_for_s=self.busy_for_fn())
        except ops.NotReady:
            self._phase(r, "go")
            return None
        except (ops.Refused, ops.BadArgument) as exc:
            return self._finish(r, "refused", exc.reason)
        except ops.Failed as exc:
            return self._finish(r, "failed", exc.reason)
        except DdeError as exc:
            log.warning("ChemStation did not answer while starting run %d: %s", r["run_id"], exc)
            return None
        return self._phase(r, "sent", report="started")

    def _give_up(self, r, now, acq, reason):
        mins = self.stuck_minutes
        self._event(now, "stuck", to=acq, method=r["method"], data_file=r["data_file"],
                    detail="vial %d waited %d min to start: %s" % (r["vial"], mins, reason))
        return self._finish(r, "refused", "not ready for %d min: %s" % (mins, reason))

    def cancel_pending(self, by):
        """An abort while a go is held: report it refused, send nothing."""
        r = self.runs.in_flight()
        if r is None or r["phase"] not in HOLDS:
            return False
        self._finish(r, "refused", "aborted before it started (%s)" % by)
        return True

    def note_abort(self, by):
        """An abort was sent for this agent's own run: report it failed once idle."""
        r = self.runs.in_flight()
        if r is not None and r["phase"] in OWNS:
            self.runs.mark_aborted(r["data_file"], by)

    # ── reports ───────────────────────────────────────────────────────────
    def _body(self, r, state, error):
        return {"state": state, "at": util.local_iso(self.clock()), "data_file": r["data_file"],
                "error": error, "status_after": self.block_fn(), "offline": bool(r["offline"])}

    def _event(self, now, kind, **kw):
        self.outbox.add_events([event(now, kind, **kw)])

    def _phase(self, r, phase, report=None):
        body = self._body(r, report, None) if report else None
        with self.ledger.txn() as db:
            self.runs.set_phase(r["data_file"], phase, db=db)
            if body is not None:
                self.outbox.add_run_report(r["run_id"], body, db=db)
        if report:
            log.info("run %d (%s): %s", r["run_id"], r["data_file"], report)
        return None

    def _finish(self, r, state, error=None):
        body = self._body(r, state, error)
        with self.ledger.txn() as db:
            self.runs.set_phase(r["data_file"], state, db=db)
            self.outbox.add_run_report(r["run_id"], body, db=db)
        log.log(logging.INFO if state == "ended" else logging.WARNING, "run %d (%s): %s%s",
                r["run_id"], r["data_file"], state, (" (%s)" % error) if error else "")
        self.next_ask = 0.0
        self.backoff = 0
        self._silent_since = None
        self._acq = self._acq_since = self._stuck_raised = None
        return None
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_go.py tests/agent/test_cs_runner.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/runner.py tests/agent/test_cs_runner_go.py
git commit -m "v9 A: Runner starts a go (interlocks, method load, run-vial, reports)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A21: Runner run problems (did not start, no injection, ERROR, stuck, silent, aborted)

**Files:**
- Modify: `agent/gc_agent/chemstation/runner.py`
- Test: `tests/agent/test_cs_runner_problems.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_runner_problems.py`:

```python
"""Spec §5 events and §18: every run problem of the agent's own run."""
import pytest

from cs_kit import Kit, go, status


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    return k


def _done(kit):
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                       # deliver everything


def _last(hub):
    return hub.cs_run_reports[-1][1]


def test_did_not_start(kit, hub, clock, cs):
    cs.fault = "no-start"
    kit.step()
    t0 = clock()
    _done(kit)
    assert kit.reports() == [(417, "started"), (417, "failed")]
    assert _last(hub)["error"].startswith("did not start: ChemStation still in STANDBY 60 s")
    assert hub.cs_events == []


def test_no_injection(kit, hub, cs):
    cs.fault = "no-injection"
    kit.step()
    _done(kit)
    assert kit.reports() == [(417, "started"), (417, "failed")]
    assert _last(hub)["error"] == "no injection: back in STANDBY without reaching RUN"
    assert [e["kind"] for e in hub.cs_events] == ["no-injection"]
    assert hub.cs_events[0]["detail"].startswith("vial 13:")


def test_error_during_the_run(kit, hub, cs):
    cs.fault = "error"
    kit.step()
    _done(kit)
    assert kit.reports()[-1] == (417, "failed")
    assert _last(hub)["error"] == "ChemStation went to ERROR during the run"


def test_stuck_in_prerun_raises_stuck_once_and_keeps_watching(kit, hub, clock, cs):
    cs.fault = "stuck-prerun"
    kit.step()
    kit.step(240, dt=5)                              # 20 minutes in PRERUN
    assert kit.runner.busy()
    stuck = [e for _k, _p, e in kit.outbox.items() if e.get("kind") == "stuck"]
    assert len(stuck) == 1 and stuck[0]["detail"] == "vial 13: PRERUN for 10 min"


def test_chemstation_silent_for_stuck_minutes_is_unknown(kit, hub, clock, cs):
    kit.step()
    kit.step(10, dt=5)
    cs.quit()
    kit.step(119, dt=5)
    assert kit.runner.busy()
    kit.step(2, dt=5)
    assert not kit.runner.busy()
    kit.step()
    assert kit.reports()[-1] == (417, "unknown")
    assert "stopped answering for 10 min" in _last(hub)["error"]


def test_a_short_silence_is_forgiven(kit, hub, clock, cs):
    kit.step()
    kit.step(10, dt=5)
    cs.quit()
    kit.step(20, dt=5)
    cs.launch()
    _done(kit)
    assert kit.reports()[-1] == (417, "ended")


def test_an_aborted_run_is_failed(kit, hub, clock, cs):
    kit.step()
    kit.step(10, dt=5)
    kit.runner.note_abort("Ryan")
    cs.execute("CPNOWAIT", "TESTABORT", False, 10)   # what the executor sends
    _done(kit)
    assert kit.reports()[-1] == (417, "failed") and _last(hub)["error"] == "aborted (Ryan)"


@pytest.mark.parametrize("seen,ok", [("GC2_R000417", True), ("gc2_r000417.D", True),
                                     ("C:\\Chem32\\1\\DATA\\GC2_R000417.D", True),
                                     ("C:/DATA/GC2_R000417", True), ("GC2_R000416", False),
                                     ("", False), (None, False)])
def test_data_written(kit, seen, ok):
    r = {"data_file": "GC2_R000417"}
    assert kit.runner._data_written(r, status(data_file=seen)) is ok


def test_data_written_from_the_folder(kit, tmp_path):
    (tmp_path / "GC2_R000417.D").mkdir()
    r = {"data_file": "GC2_R000417"}
    assert kit.runner._data_written(r, status(data_file="OTHER", data_path=str(tmp_path)))
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_problems.py -q`
Expected: FAIL — `AttributeError: 'Runner' object has no attribute '_data_written'`, and the problem runs never finish.

- [ ] **Step 3: Implement** — in `agent/gc_agent/chemstation/runner.py`, replace the whole `_watch` method (from `def _watch(self, r, st, now):` up to, not including, `# ── starting a held go`) with:

```python
    def _watch(self, r, st, now):
        ph = r["phase"]
        if ph in HOLDS:
            return self._start(r, st, now)
        if st is None:
            if self._silent_since is None:
                self._silent_since = now
            if now - self._silent_since >= self.stuck_minutes * 60:
                return self._finish(r, "unknown", "ChemStation stopped answering for %d min during"
                                    " the run" % self.stuck_minutes)
            return None
        self._silent_since = None
        acq = st.get("acq_status")
        if acq != self._acq:
            self._acq, self._acq_since, self._stuck_raised = acq, now, None
        if acq in ERROR_STATES:
            return self._finish(r, "failed", "ChemStation went to %s during the run" % acq)
        if r["aborted_by"] and is_idle(st):
            return self._finish(r, "failed", "aborted (%s)" % r["aborted_by"])
        if ph == "sent":
            if acq in ("RUN", "POSTRUN"):
                return self._phase(r, "running", report="running")
            if ops.run_started(st):
                return self._phase(r, "started")
            if now - r["phase_ts"] >= ops.RUN_START_CHECK_S:
                return self._finish(r, "failed", "did not start: ChemStation still in STANDBY %d s"
                                    " after the run command" % ops.RUN_START_CHECK_S)
            return None
        if ph == "started":
            if acq in ("RUN", "POSTRUN"):
                return self._phase(r, "running", report="running")
            if is_idle(st):
                return self._no_injection(r, st, now, "back in %s without reaching RUN" % acq)
            return self._check_stuck(r, now)
        if is_idle(st):
            if self._data_written(r, st):
                return self._finish(r, "ended")
            return self._no_injection(r, st, now, "the run ended but %s was not written"
                                      % r["data_file"])
        return None

    def _check_stuck(self, r, now):
        """Spec §5 stuck: the agent's run sits in PRERUN, INJECTING or
        NOTREADY for stuck_minutes (raised once per state; the run is kept)."""
        acq = self._acq
        if acq not in ("PRERUN", "INJECTING", "NOTREADY") or self._stuck_raised == acq:
            return None
        if self._acq_since is None or now - self._acq_since < self.stuck_minutes * 60:
            return None
        self._stuck_raised = acq
        self._event(now, "stuck", to=acq, method=r["method"], data_file=r["data_file"],
                    detail="vial %d: %s for %d min" % (r["vial"], acq, self.stuck_minutes))
        return None

    def _no_injection(self, r, st, now, why):
        self._event(now, "no-injection", to=st.get("acq_status"), method=r["method"],
                    data_file=r["data_file"], detail="vial %d: %s" % (r["vial"], why))
        return self._finish(r, "failed", "no injection: " + why)

    def _data_written(self, r, st):
        """ChemStation's _DataFile$ names the run's data file (bare, with
        .D, or as a path), or <data_path>/<data_file>.D exists."""
        want = r["data_file"].casefold()
        got = (st.get("data_file") or "").replace("/", "\\").rsplit("\\", 1)[-1].casefold()
        if got and got in (want, want + ".d"):
            return True
        dp = st.get("data_path")
        return bool(dp) and os.path.isdir(os.path.join(dp, r["data_file"] + ".D"))

```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_problems.py tests/agent/test_cs_runner_go.py tests/agent/test_cs_runner.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/runner.py tests/agent/test_cs_runner_problems.py
git commit -m "v9 A: Runner run problems (no start, no injection, ERROR, stuck, silent, abort)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A22: Runner after a restart

**Files:**
- Modify: `agent/gc_agent/chemstation/runner.py`
- Test: `tests/agent/test_cs_runner_restart.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_runner_restart.py`:

```python
"""Spec §5 Restart: a run in flight when the agent started is reported
unknown with the status now, and the next ask says restarted."""
import pytest

from cs_kit import Kit, go


@pytest.fixture
def first(tmp_path, hub, clock, cs, phase0_done):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    return k


def test_a_run_in_flight_is_reported_unknown(first, tmp_path, hub, clock, cs):
    hub.cs_next_script = [(200, go())]
    first.step()
    assert first.run_until(lambda: first.runs.in_flight()["phase"] == "running")
    second = Kit(tmp_path, hub, clock, cs)              # the agent restarted
    second.runner.set_sequence(5)
    second.step()
    assert second.runs.in_flight() is None
    assert second.runner.owns_run()                    # still its run until ChemStation is idle
    second.step()
    assert second.reports()[-1] == (417, "unknown")
    body = hub.cs_run_reports[-1][1]
    assert body["error"] == "the agent restarted while this run was running"
    assert body["status_after"]["acq_status"] == "RUN"
    assert hub.cs_next_calls[-1][1]["restarted"] is True
    assert second.run_until(lambda: not second.runner.owns_run())
    assert len(cs.runs) == 1


def test_a_held_go_is_reported_unknown_too(first, tmp_path, hub, clock, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    first.step()
    second = Kit(tmp_path, hub, clock, cs)
    second.step()
    assert second.runs.in_flight() is None and not second.runner.owns_run()
    assert second.outbox.items()[-1][2]["error"] == "the agent restarted while this run was go"
    cs.force = None
    second.runner.set_sequence(5)
    second.step()
    assert cs.executed == []


def test_nothing_in_flight_nothing_reported(first, tmp_path, hub, clock, cs):
    second = Kit(tmp_path, hub, clock, cs)
    second.step()
    assert second.outbox.pending() == 0
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_restart.py -q`
Expected: FAIL — the second runner keeps watching the old run (no `unknown` report).

- [ ] **Step 3: Implement** — in `agent/gc_agent/chemstation/runner.py`, replace the whole `step` method with:

```python
    def step(self, st):
        """One pass with the latest status read (None: ChemStation silent)."""
        now = self.clock()
        if not self._recovered:
            self._recover()
        if self.orphan and st is not None and is_idle(st):
            self.orphan = False
        r = self.runs.in_flight()
        if r is None:
            self._maybe_ask(now)
            r = self.runs.in_flight()
            if r is None:
                return
        self._watch(r, st, now)

    def _recover(self):
        """Spec §5 Restart: a run held or in flight when the agent started is
        reported unknown (with the status now). A run ChemStation may still be
        doing stays this agent's (no external-run) until ChemStation is idle."""
        self._recovered = True
        r = self.runs.in_flight()
        if r is None:
            return
        self.orphan = r["phase"] in OWNS
        self._finish(r, "unknown", "the agent restarted while this run was %s" % r["phase"])
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_runner_restart.py tests/agent/test_cs_runner_problems.py tests/agent/test_cs_runner_go.py tests/agent/test_cs_runner.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/runner.py tests/agent/test_cs_runner_restart.py
git commit -m "v9 A: Runner reports a run in flight at restart as unknown" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A23: The offline lease (spec D17)

**Files:**
- Modify: `agent/gc_agent/chemstation/runner.py`, `tests/agent/cs_kit.py`
- Test: `tests/agent/test_cs_lease.py`

Rules implemented (master §5 "Offline lease"): the newest lease is kept in `ledger.db` (kv `cs_lease`). A lease run starts only when no run is held or in flight, at least `LEASE_WAIT_S` (120 s) after the previous run **ended**, and the latest HTTP try (an outbox delivery or `/next`, on both addresses: `cs_post` already retries `lan_url` on a 5xx or Cloudflare block, and `HubClient` on network errors) was unreachable (network error, timeout, 5xx, Cloudflare block). Any `/next` answer that is not unreachable voids it (a `go` replaces it); so does any 4xx on an outbox delivery, a heartbeat naming another or no sequence, expiry, a restart (a new `Runner`), consent off, the runner's own problem events (`stuck`, `no-injection`) and any `failed`/`refused`/`unknown` finish. The bridge also voids it on the poller's problem events (Task A28). Reports of lease runs carry `offline: true`.

- [ ] **Step 1: Write the failing test** — in `tests/agent/cs_kit.py`, add as the last line of `Kit.__init__`:

```python
        self.outbox.on_try = self.runner.note_try
```

`tests/agent/test_cs_lease.py`:

```python
"""Spec D17: while the hub is unreachable the GC runs its lease up to and
including the next QC, then waits; any hub answer ends the lease."""
import json
import time

import pytest

from cs_kit import HOLD, Kit, go, run
from fakehub import FakeHub
from fakes.fake_chemstation import Timing

L1 = run(418, vial=14, name="S1")
L2 = run(419, vial=15, name="S2")
QC = run(420, vial=2, name="AF26", kind="qc")
AFTER = run(421, vial=16, name="S4")


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def started(cs):
    return [c.split('"')[1] for c in cs.executed_commands() if c.startswith("RunMethod")]


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    cs.timing = Timing(prerun=5.0, injecting=5.0, run=30.0, postrun=5.0, cooldown=20.0)
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    return k


def _go_with_lease(kit, lease, expires_in=3600):
    kit.hub.cs_next_script = [(200, go(lease=lease, expires=iso(kit.clock() + expires_in)))]
    kit.step()
    assert started(kit.cs) == ["GC2_R000417"]


def test_the_lease_runs_through_its_qc_then_stops(kit, hub, clock, cs):
    _go_with_lease(kit, [L1, L2, QC, AFTER])
    stored = json.loads(kit.ledger.get_kv("cs_lease"))
    assert [r["id"] for r in stored["runs"]] == [418, 419, 420]
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    t_end = clock()
    assert kit.run_until(lambda: len(started(cs)) == 2, limit=60)
    assert clock() - t_end >= 120
    assert kit.run_until(lambda: len(started(cs)) == 4, limit=400)
    kit.step(720, dt=5)                                   # an hour more: nothing after the QC
    assert started(cs) == ["GC2_R000417", "GC2_R000418", "GC2_R000419", "GC2_R000420"]
    assert kit.runs.in_flight() is None and kit.runner.lease == []
    n_next = len(hub.cs_next_calls)
    hub.come_back()
    assert kit.run_until(lambda: len(hub.cs_next_calls) > n_next, limit=200)
    got = [(rid, b["state"], b["offline"]) for rid, b in hub.cs_run_reports]
    want = [(417, s, False) for s in ("started", "running", "ended")]
    for rid in (418, 419, 420):
        want += [(rid, s, True) for s in ("started", "running", "ended")]
    assert got == want
    paths = [r.path for r in hub.requests]
    assert max(i for i, p in enumerate(paths) if "/runs/" in p) < \
        max(i for i, p in enumerate(paths) if p.endswith("/next"))


def test_a_502_from_cloudflare_counts_as_unreachable(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("502")
    assert kit.run_until(lambda: len(started(cs)) == 2, limit=200)


@pytest.mark.parametrize("answer", [
    (200, HOLD), (200, {"decision": "stop", "reason": "stopped", "run": None}),
    (401, {"error": "sign in"}), (404, {"error": "no such sequence"}),
    (200, b"<html>not json</html>")])
def test_any_hub_answer_voids_the_lease(kit, hub, cs, answer):
    _go_with_lease(kit, [L1, QC])
    hub.cs_next_script = [answer]
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                           # deliver, ask: the answer
    assert kit.runner.lease == [] and kit.ledger.get_kv("cs_lease") == ""
    hub.go_down("refused")
    kit.step(120, dt=5)
    assert started(cs) == ["GC2_R000417"]


def test_a_4xx_on_a_report_voids_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    hub.cs_run_script = [(401, {"error": "sign in"})]
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()
    assert kit.runner.lease == []


def test_an_answer_on_the_lan_address_voids_the_lease(tmp_path, hub, clock, cs, phase0_done):
    lan = FakeHub().start()
    try:
        k = Kit(tmp_path, hub, clock, cs, lan_url=lan.url)
        k.runner.set_sequence(5)
        _go_with_lease(k, [L1, QC])
        hub.go_down("502")
        assert k.run_until(lambda: k.runs.in_flight() is None)
        k.step(60, dt=5)
        assert k.runner.lease == [] and started(cs) == ["GC2_R000417"]
        assert lan.cs_next_calls
    finally:
        lan.stop()


def test_a_restart_ends_the_lease(kit, tmp_path, hub, clock, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    again = Kit(tmp_path, hub, clock, cs)
    again.runner.set_sequence(5)
    assert again.ledger.get_kv("cs_lease") == ""
    again.step(120, dt=5)
    assert started(cs) == ["GC2_R000417"]


def test_consent_off_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.consent = False
    kit.step()
    kit.consent = True
    kit.step(120, dt=5)
    assert kit.runner.lease == [] and started(cs) == ["GC2_R000417"]


def test_a_run_problem_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, L2, QC])
    hub.go_down("refused")
    cs.fault = "no-injection"                            # L1 will not inject
    assert kit.run_until(lambda: len(started(cs)) == 2, limit=200)
    kit.step(200, dt=5)
    assert started(cs) == ["GC2_R000417", "GC2_R000418"]
    assert kit.runner.lease == []


def test_a_refused_start_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, L2, QC])
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    cs.inst_name = "GC1"
    kit.step(200, dt=5)
    assert started(cs) == ["GC2_R000417"] and kit.runner.lease == []


def test_the_lease_expires(kit, hub, cs):
    _go_with_lease(kit, [L1, QC], expires_in=60)
    hub.go_down("refused")
    kit.step(120, dt=5)
    assert started(cs) == ["GC2_R000417"] and kit.runner.lease == []


def test_another_or_no_sequence_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    kit.runner.set_sequence(None)
    assert kit.runner.lease == []


def test_a_qc_go_carries_no_lease(kit, hub):
    hub.cs_next_script = [(200, go(kind="qc", lease=[L1],
                                   expires=iso(kit.clock() + 3600)))]
    kit.step()
    assert kit.runner.lease == []


def test_a_go_replaces_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, L2, QC])
    hub.cs_next_script = [(200, go(run_id=430, lease=[run(431, vial=20, kind="qc")],
                                   expires=iso(kit.clock() + 3600)))]
    assert kit.run_until(lambda: len(started(cs)) == 2)
    assert [r["id"] for r in kit.runner.lease] == [431]
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_lease.py -q`
Expected: FAIL — `AttributeError: 'Runner' object has no attribute 'note_try'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/chemstation/runner.py`:

(a) change the line `from .poller import ERROR_STATES, event, is_idle` to:

```python
from .poller import ERROR_STATES, PROBLEM_KINDS, event, is_idle
```

(b) append to the end of `Runner.__init__`:

```python
        # the offline lease (spec D17); a restart always starts without one
        self.lease = []
        self.lease_seq = None
        self.lease_expires = None
        self.last_end_ts = None
        self.hub_unreachable = False
        if self.ledger.get_kv(LEASE_KEY):
            log.info("dropping the lease kept before the agent restarted")
        self.ledger.set_kv(LEASE_KEY, "")
```

(c) replace the whole `set_sequence` method with:

```python
    def set_sequence(self, seq_id):
        """The heartbeat answer's cs_sequence id (None: no active sequence).
        Another (or no) sequence ends the lease."""
        if seq_id == self.seq_id:
            return
        self.void_lease("the hub names sequence %s now" % (seq_id,))
        self.seq_id = seq_id
        self.next_ask = 0.0
        self.backoff = 0
        if seq_id is None:
            self.stopped_seq = None
```

(d) replace the whole `step` method with:

```python
    def step(self, st):
        """One pass with the latest status read (None: ChemStation silent)."""
        now = self.clock()
        if not self._recovered:
            self._recover()
        if self.orphan and st is not None and is_idle(st):
            self.orphan = False
        self._lease_checks(now)
        r = self.runs.in_flight()
        if r is None:
            self._maybe_ask(now)
            r = self.runs.in_flight()
            if r is None:
                return
        self._watch(r, st, now)
```

(e) replace the whole `_maybe_ask` method with:

```python
    def _maybe_ask(self, now):
        if self.seq_id is None or self.seq_id == self.stopped_seq:
            return
        if self._lease_due(now):
            return
        if now < self.next_ask:
            return
        client = self.client_fn()
        if client is None:
            return
        if self.outbox.deliver(client) > 0:
            return
        seq = self.seq_id
        body = {"restarted": self.restarted, "status": self.block_fn()}
        try:
            resp = client.cs_next(seq, body, timeout=self.next_timeout)
        except NetworkError as exc:
            self.note_try("unreachable")
            self._back_off(now, "network error: %s" % exc)
            return
        if unreachable(resp):
            self.note_try("unreachable")
            self._back_off(now, "HTTP %d, the hub is unreachable" % resp.status)
            return
        self.hub_unreachable = False
        if resp.status == 200:
            self.restarted = False
        decision, run, why = parse_next(resp)
        self.last_answer = (decision, why)
        if decision == "go":
            lease, expires = parse_lease(resp.json, run, now)
            self.void_lease("the hub said go")
            if self._accept(seq, run):
                self.backoff = 0
                self._store_lease(seq, lease, expires)
            else:
                self._back_off(now, "the hub named a data file this PC already used")
            return
        self.void_lease("the hub answered: %s" % (why or decision))
        if decision == "hold":
            self.backoff = 0
            self.next_ask = now + HOLD_ASK_S
        elif decision == "stop":
            self.backoff = 0
            self.stopped_seq = seq
            log.info("the hub said stop for sequence %d (%s)", seq, why)
        else:
            log.warning("sequence %d: starting nothing (%s)", seq, why)
            self._back_off(now, why)
```

(f) replace the whole `_event` method with:

```python
    def _event(self, now, kind, **kw):
        self.outbox.add_events([event(now, kind, **kw)])
        if kind in PROBLEM_KINDS:
            self.void_lease("run problem: %s" % kind)
```

(g) replace the whole `_finish` method with:

```python
    def _finish(self, r, state, error=None):
        body = self._body(r, state, error)
        with self.ledger.txn() as db:
            self.runs.set_phase(r["data_file"], state, db=db)
            self.outbox.add_run_report(r["run_id"], body, db=db)
        log.log(logging.INFO if state == "ended" else logging.WARNING, "run %d (%s): %s%s",
                r["run_id"], r["data_file"], state, (" (%s)" % error) if error else "")
        self.next_ask = 0.0
        self.backoff = 0
        self._silent_since = None
        self._acq = self._acq_since = self._stuck_raised = None
        if state == "ended":
            self.last_end_ts = self.clock()
        else:
            self.last_end_ts = None
            self.void_lease("run %d %s" % (r["run_id"], state))
        return None
```

(h) append to the `Runner` class:

```python
    # ── the offline lease (spec D17) ──────────────────────────────────────
    def note_try(self, cls):
        """One HTTP try's class (outbox deliveries and /next): 'unreachable',
        'delivered' or 'answered'. Any answer from the hub ends the lease."""
        self.hub_unreachable = cls == "unreachable"
        if cls == "answered":
            self.void_lease("the hub answered an outbox report")

    def void_lease(self, why):
        if not self.lease and self.lease_seq is None:
            return
        if self.lease:
            log.info("the lease of %d run(s) ended: %s", len(self.lease), why)
        self.lease = []
        self.lease_seq = None
        self.lease_expires = None
        self._save_lease()

    def _store_lease(self, seq, runs, expires):
        if not runs:
            return
        self.lease = list(runs)
        self.lease_seq = seq
        self.lease_expires = expires
        self._save_lease()
        log.info("lease: %d run(s) up to run %d, until %s", len(runs), runs[-1]["id"],
                 util.local_iso(expires))

    def _save_lease(self):
        value = ""
        if self.lease:
            value = json.dumps({"seq_id": self.lease_seq, "runs": self.lease,
                                "expires_ts": self.lease_expires})
        self.ledger.set_kv(LEASE_KEY, value)

    def _lease_checks(self, now):
        if not self.lease:
            return
        if self.lease_expires is not None and now >= self.lease_expires:
            self.void_lease("it expired")
        elif not self.consent_fn():
            self.void_lease("remote control was turned off at this PC")

    def _lease_due(self, now):
        """Start the lease's next run: the previous run ended at least
        LEASE_WAIT_S ago and the latest try at the hub was unreachable."""
        if not self.lease or self.last_end_ts is None or not self.hub_unreachable:
            return False
        if now - self.last_end_ts < LEASE_WAIT_S:
            return False
        run = self.lease.pop(0)
        seq = self.lease_seq
        self._save_lease()
        if not self._accept(seq, run, offline=True):
            self.void_lease("a lease run's data file was already used")
            return False
        log.warning("the hub has been unreachable for %d s: run %d (vial %d) starts from the"
                    " lease", int(now - self.last_end_ts), run["id"], run["vial"])
        return True
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_lease.py tests/agent/test_cs_runner.py tests/agent/test_cs_runner_go.py tests/agent/test_cs_runner_problems.py tests/agent/test_cs_runner_restart.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/runner.py tests/agent/cs_kit.py tests/agent/test_cs_lease.py
git commit -m "v9 A: offline lease (D17): run up to the next QC while the hub is unreachable" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A24: executor.py, control requests

**Files:**
- Create: `agent/gc_agent/chemstation/executor.py`
- Test: `tests/agent/test_cs_executor.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_executor.py`:

```python
"""Control requests (spec §15, master §5): accepted first (and only a 200
runs it), consent, phase 0, abort and its post-check."""
import pytest

from cs_kit import Kit, go
from gc_agent.chemstation import ops
from gc_agent.chemstation.executor import Executor
from gc_agent.chemstation.poller import read_status

RID = "csr_0123456789abcdef"


def req(op, args=None, rid=RID, by="Ryan"):
    return {"id": rid, "op": op, "args": {} if args is None else args, "issued_by": by,
            "issued_at": "2026-12-01T10:00:00Z", "expires_at": "2026-12-01T10:02:00Z"}


@pytest.fixture
def kit(tmp_path, hub, clock, cs):
    return Kit(tmp_path, hub, clock, cs)


@pytest.fixture
def ex(kit):
    kit.heartbeats_asked = 0

    def ask():
        kit.heartbeats_asked += 1
    kit.poll()
    return Executor(kit.outbox, kit.runner, client_fn=lambda: kit.client,
                    transport_fn=lambda: kit.cs, consent_fn=lambda: kit.consent,
                    block_fn=kit.block, clock=kit.clock, request_heartbeat=ask)


def states(kit, hub):
    kit.outbox.deliver(kit.client)
    return [(rid, b["state"]) for rid, b in hub.cs_control_reports]


def test_wake_accepts_wakes_and_asks_for_a_heartbeat(kit, ex, hub):
    kit.runner.stopped_seq = 5
    kit.consent = False                                   # wake needs no consent
    assert ex.handle(req("wake")) == "done"
    assert kit.runner.stopped_seq is None and kit.heartbeats_asked == 1
    assert states(kit, hub) == [(RID, "accepted"), (RID, "done")]


def test_a_409_on_accepted_runs_nothing(kit, ex, hub, cs):
    hub.cs_control_script = {RID: [(409, {"error": "expired", "state": "expired"})]}
    kit.runner.stopped_seq = 5
    assert ex.handle(req("wake")) == "not-accepted"
    assert kit.runner.stopped_seq == 5 and kit.outbox.pending() == 0


def test_no_answer_to_accepted_runs_nothing(kit, ex, hub, cs):
    hub.go_down("refused")
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "not-accepted"
    assert cs.executed == [] and kit.outbox.pending() == 0


def test_load_method(kit, ex, hub, cs):
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "done"
    assert cs.executed_commands() == ['LoadMethod _MethPath$, "GASOLINE.M"']
    assert states(kit, hub) == [(RID, "accepted"), (RID, "done")]
    assert hub.cs_control_reports[-1][1]["detail"] == "loaded GASOLINE.M"


@pytest.mark.parametrize("args", [{}, {"method": "x"}, {"method": "A.M", "more": 1},
                                  {"method": 'A.M"; Print "x'}, ["A.M"]])
def test_load_method_bad_arguments(kit, ex, hub, cs, args):
    assert ex.handle(req("load-method", args)) == "refused"
    assert cs.executed == []
    assert states(kit, hub) == [(RID, "refused")]
    assert hub.cs_control_reports[-1][1]["error"] == "bad arguments"


def test_consent_off_refuses_without_accepting(kit, ex, hub, cs):
    kit.consent = False
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "refused"
    assert states(kit, hub) == [(RID, "refused")] and cs.executed == []
    assert hub.cs_control_reports[-1][1]["error"] == ops.CONSENT_OFF


def test_load_method_refused_while_a_run_is_held(kit, ex, hub, cs, phase0_done):
    cs.force = ("NOTREADY", 0)
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "refused"
    assert cs.executed == []


def test_load_method_failure(kit, ex, hub, cs):
    assert ex.handle(req("load-method", {"method": "NOPE.M"})) == "failed"
    assert states(kit, hub) == [(RID, "accepted"), (RID, "failed")]


def test_chemstation_not_connected(kit, hub, cs):
    ex = Executor(kit.outbox, kit.runner, client_fn=lambda: kit.client,
                  transport_fn=lambda: None, consent_fn=lambda: True, block_fn=kit.block,
                  clock=kit.clock)
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "refused"


def test_abort_in_phase0_is_refused(kit, ex, hub, cs):
    assert ex.handle(req("abort")) == "refused"
    assert states(kit, hub) == [(RID, "refused")] and cs.executed == []
    assert hub.cs_control_reports[-1][1]["error"] == ops.PHASE0


def test_abort_a_running_vial(kit, ex, hub, clock, cs, phase0_done):
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step(10, dt=5)
    assert ex.handle(req("abort")) == "sent"
    assert cs.executed_commands()[-1] == "TESTABORT"
    ex.step(read_status(cs))
    kit.step()
    assert states(kit, hub)[-1] == (RID, "done")
    assert [s for _r, s in kit.reports()][-1] == "failed"
    assert hub.cs_run_reports[-1][1]["error"] == "aborted (Ryan)"


def test_abort_with_nothing_running(kit, ex, hub, cs, phase0_done):
    assert ex.handle(req("abort")) == "done"
    assert cs.executed == []
    assert states(kit, hub) == [(RID, "accepted"), (RID, "done")]
    assert hub.cs_control_reports[-1][1]["detail"] == "nothing was running"


def test_abort_cancels_a_held_go(kit, ex, hub, cs, phase0_done):
    cs.force = ("NOTREADY", 0)
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert ex.handle(req("abort")) == "done"
    assert cs.executed == []
    assert kit.runs.in_flight() is None
    assert states(kit, hub)[-1] == (RID, "done")
    assert hub.cs_control_reports[-1][1]["detail"] == "cancelled the vial waiting to start"


def test_abort_post_check_times_out(kit, ex, hub, clock, cs, phase0_done):
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step(10, dt=5)
    ex.handle(req("abort"))
    cs.force = ("RUN", 1)                                  # ChemStation ignores the abort
    clock.advance(119)
    ex.step(read_status(cs))
    assert ex.pending_abort is not None
    clock.advance(1)
    ex.step(read_status(cs))
    assert states(kit, hub)[-1] == (RID, "failed")
    assert "still RUN 120 s after the abort" in hub.cs_control_reports[-1][1]["error"]


@pytest.mark.parametrize("bad", [None, "x", {"id": "../x", "op": "wake"}, {"op": "wake"},
                                 {"id": "a" * 65, "op": "wake"}])
def test_malformed_requests_are_ignored(kit, ex, hub, bad):
    assert ex.handle(bad) == "ignored"
    assert hub.requests == [] and kit.outbox.pending() == 0


@pytest.mark.parametrize("op", ["run-macro", "load-sequence", "", None, 5])
def test_unknown_ops_are_refused(kit, ex, hub, cs, op):
    assert ex.handle(dict(req("wake"), op=op)) == "refused"
    assert states(kit, hub) == [(RID, "refused")] and cs.executed == []
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_executor.py -q`
Expected: FAIL — `ImportError: cannot import name 'Executor'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/executor.py`:

```python
"""Control requests (spec §15, master §5): wake, load-method, abort.

A request is checked (shape, op, phase 0, arguments, local consent,
ChemStation connected) and refused through the outbox when that fails.
Otherwise the executor POSTs ``accepted`` and runs the op only on HTTP 200;
409 (cancelled or expired), any other status or a network error means it
does not run. The final done/refused/failed report goes through the
outbox. abort first cancels a held go; its post-check (idle within
ops.ABORT_CHECK_S) is evaluated by step() on later reads. wake needs no
consent: it only makes the runner ask the hub."""
from __future__ import annotations

import logging
import re
import time

from ..client import NetworkError
from . import ops, rules
from .poller import is_running, read_status
from .transport import DdeError

log = logging.getLogger("gc_agent.chemstation.executor")

OPS = ("wake", "load-method", "abort")
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


class Executor:
    def __init__(self, outbox, runner, client_fn, transport_fn, consent_fn, block_fn,
                 clock=time.time, request_heartbeat=None):
        self.outbox = outbox
        self.runner = runner
        self.client_fn = client_fn
        self.transport_fn = transport_fn
        self.consent_fn = consent_fn
        self.block_fn = block_fn
        self.clock = clock
        self.request_heartbeat = request_heartbeat
        self.pending_abort = None            # (request id, deadline)

    def handle(self, req):
        """One control request. Returns what happened: ignored, not-accepted,
        refused, done, failed, or sent (an abort awaiting its post-check)."""
        if not isinstance(req, dict):
            log.warning("ignoring a control request that is not an object")
            return "ignored"
        rid = req.get("id")
        if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
            log.warning("ignoring a control request with a bad id")
            return "ignored"
        op = req.get("op")
        args = req.get("args")
        if args is None:
            args = {}
        by = req.get("issued_by")
        by = by[:100] if isinstance(by, str) and by.strip() else "the hub"
        if not isinstance(op, str) or op not in OPS:
            return self._final(rid, "refused", error="unknown op")
        if not isinstance(args, dict):
            return self._final(rid, "refused", error="bad arguments")
        log.info("control request %s: %s from %s", rid, op, by)
        if op == "wake":
            if args:
                return self._final(rid, "refused", error="bad arguments")
            if not self._accept(rid):
                return "not-accepted"
            self.runner.wake()
            if self.request_heartbeat is not None:
                self.request_heartbeat()
            return self._final(rid, "done", detail="asking the hub for the next vial")
        if not ops.supported(op):
            return self._final(rid, "refused", error=ops.PHASE0)
        if op == "load-method":
            if set(args) != {"method"} or not rules.valid_method(args["method"]):
                return self._final(rid, "refused", error="bad arguments")
        elif args:
            return self._final(rid, "refused", error="bad arguments")
        consent = bool(self.consent_fn())
        if not consent:
            return self._final(rid, "refused", error=ops.CONSENT_OFF)
        t = self.transport_fn()
        if t is None:
            return self._final(rid, "refused", error="ChemStation is not connected")
        if op == "load-method" and self.runner.busy():
            return self._final(rid, "refused", error="a run is starting or in flight")
        if not self._accept(rid):
            return "not-accepted"
        if op == "load-method":
            return self._load(rid, t, args["method"], consent)
        return self._abort(rid, t, by, consent)

    def step(self, st):
        """abort's post-check on the latest read."""
        if self.pending_abort is None:
            return
        rid, deadline = self.pending_abort
        if ops.abort_done(st):
            self.pending_abort = None
            self._final(rid, "done", detail="ChemStation stopped the run")
        elif self.clock() >= deadline:
            self.pending_abort = None
            acq = st.get("acq_status") if st else None
            self._final(rid, "failed", error="ChemStation was still %s %d s after the abort"
                        % (acq or "not answering", ops.ABORT_CHECK_S))

    # ── helpers ───────────────────────────────────────────────────────────
    def _accept(self, rid):
        client = self.client_fn()
        if client is None:
            return False
        body = {"state": "accepted", "detail": None, "error": None, "status_after": None}
        try:
            r = client.cs_control_report(rid, body)
        except NetworkError as exc:
            log.warning("request %s: the hub did not confirm it (%s); not running it", rid, exc)
            return False
        if r.status == 200:
            return True
        if r.status == 409:
            log.warning("request %s was cancelled or has expired at the hub; not running it", rid)
        else:
            log.warning("request %s: the hub answered HTTP %d to accepted; not running it", rid,
                        r.status)
        return False

    def _final(self, rid, state, detail=None, error=None):
        self.outbox.add_control_report(rid, {"state": state, "detail": detail, "error": error,
                                             "status_after": self.block_fn()})
        log.info("request %s: %s%s", rid, state, (" (%s)" % (error or detail)) if (error or detail)
                 else "")
        return state

    def _load(self, rid, t, method, consent):
        try:
            ops.load_method(t, method, consent)
        except ops.Refused as exc:
            return self._final(rid, "refused", error=exc.reason)
        except (ops.Failed, ops.BadArgument) as exc:
            return self._final(rid, "failed", error=exc.reason)
        except DdeError as exc:
            return self._final(rid, "failed", error="ChemStation did not answer: %s" % exc)
        return self._final(rid, "done", detail="loaded %s" % method)

    def _abort(self, rid, t, by, consent):
        cancelled = self.runner.cancel_pending(by)
        try:
            st = read_status(t)
        except DdeError as exc:
            return self._final(rid, "failed", error="ChemStation did not answer: %s" % exc)
        if not is_running(st):
            return self._final(rid, "done", detail="cancelled the vial waiting to start"
                               if cancelled else "nothing was running")
        self.runner.note_abort(by)
        try:
            ops.abort(t, consent)
        except ops.Refused as exc:
            return self._final(rid, "refused", error=exc.reason)
        except ops.Failed as exc:
            return self._final(rid, "failed", error=exc.reason)
        except DdeError as exc:
            return self._final(rid, "failed", error="ChemStation did not answer: %s" % exc)
        self.pending_abort = (rid, self.clock() + ops.ABORT_CHECK_S)
        return "sent"
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_executor.py tests/agent/test_cs_ops_ast.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/executor.py tests/agent/test_cs_executor.py
git commit -m "v9 A: executor (accepted first, consent, phase 0, abort post-check)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A25: The hook macro and its log reader

**Files:**
- Create: `agent/gc_agent/chemstation/hooks/asap_hooks.mac`
- Modify: `agent/gc_agent/chemstation/poller.py`
- Test: `tests/agent/test_cs_hooklog.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_hooklog.py`:

```python
"""The optional hook macro (spec §4) and the reader of its log."""
import time
from pathlib import Path

from gc_agent.chemstation.poller import HookLog
from gc_agent.ledger import Ledger

MAC = Path(__file__).resolve().parents[2] / "agent" / "gc_agent" / "chemstation" / "hooks" \
    / "asap_hooks.mac"


def test_the_macro_ships_and_says_what_to_verify():
    text = MAC.read_bytes().decode("ascii")
    for part in ('"PreRun"', '"PostRun"', '"LoadMethod"', '"CloseApp"', "cs_events.log",
                 "VERIFY IN PHASE 0", "_MethFile$", "_DataFile$", "Chr$(9)"):
        assert part in text, part


def _log(tmp_path, clock):
    p = tmp_path / "cs_events.log"
    p.write_bytes(b"2026-12-01 08:00:00\tPreRun\tOLD.M\tOLD01\r\n")
    return p, HookLog(p, Ledger(tmp_path / "ledger.db"), clock=clock)


def test_first_sight_starts_at_the_end(tmp_path, clock):
    p, h = _log(tmp_path, clock)
    assert h.exists() and h.read_new() == []
    with open(str(p), "ab") as fh:
        fh.write(b"2026-12-01 09:00:00\tPreRun\tDIESEL.M\tGC2_R000417\r\n"
                 b"2026-12-01 09:12:00\tPostRun\tDIESEL.M\tGC2_R000417\r\n"
                 b"12/01/2026 09:13:00\tLoadMethod\tGASOLINE.M\t\r\n"
                 b"garbage line\r\n"
                 b"2026-12-01 09:14:00\tSomethingElse\tX\tY\r\n"
                 b"2026-12-01 09:15:00\tClose App\t\t\r\n"
                 b"2026-12-01 09:16:00\tPreRun\tPARTIAL")
    evs = h.read_new()
    h.commit()
    assert [e["kind"] for e in evs] == ["pre-run", "post-run", "method-loaded", "cs-closed"]
    assert evs[0]["at"] == time.mktime(time.strptime("2026-12-01 09:00:00", "%Y-%m-%d %H:%M:%S"))
    assert (evs[0]["method"], evs[0]["data_file"]) == ("DIESEL.M", "GC2_R000417")
    assert evs[2]["data_file"] is None and evs[0]["detail"] == "ChemStation hook"
    assert h.read_new() == []                              # the partial line waits
    with open(str(p), "ab") as fh:
        fh.write(b"\tGC2_R000418\r\n")
    assert [e["data_file"] for e in h.read_new()] == ["GC2_R000418"]


def test_an_uncommitted_read_is_read_again(tmp_path, clock):
    p, h = _log(tmp_path, clock)
    h.read_new()
    with open(str(p), "ab") as fh:
        fh.write(b"2026-12-01 09:00:00\tPreRun\tA.M\tB\r\n")
    assert len(h.read_new()) == 1
    assert len(h.read_new()) == 1
    h.commit()
    assert h.read_new() == []


def test_a_truncated_log_starts_again(tmp_path, clock):
    p, h = _log(tmp_path, clock)
    h.read_new()
    p.write_bytes(b"bad time\tPostRun\tA.M\tB\n")
    evs = h.read_new()
    assert [e["kind"] for e in evs] == ["post-run"] and evs[0]["at"] == clock()


def test_no_log_file(tmp_path, clock):
    h = HookLog(tmp_path / "none.log", Ledger(tmp_path / "l.db"), clock=clock)
    assert not h.exists() and h.read_new() == []
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_hooklog.py -q`
Expected: FAIL — `ImportError: cannot import name 'HookLog'`.

- [ ] **Step 3: Implement** — create `agent/gc_agent/chemstation/hooks/asap_hooks.mac` (ASCII):

```
! ASAP Labs GC agent: ChemStation hook macro (spec 4; optional).
! Appends one tab-separated line per hook to the agent's cs_events.log:
!   <date> <time> TAB <hook> TAB <_MethFile$> TAB <_DataFile$>
! The bridge works without it; with it the agent's timeline gains pre-run,
! post-run, method-loaded and cs-closed events.
!
! Install (DEPLOY.md, by a person at the GC PC):
!   1. Copy this file into ChemStation's CORE folder.
!   2. Set ASAP_LogFile$ below to <agent root>\cs_events.log, i.e.
!      %LOCALAPPDATA%\ASAPLabs\gc-agent\cs_events.log for the user the
!      agent runs as (ChemStation macros do not expand %LOCALAPPDATA%).
!   3. Add the line   MACRO "asap_hooks.mac", GO   to ChemStation's user.mac.
!
! VERIFY IN PHASE 0 on GC-2 before relying on it: the hook names (PreRun,
! PostRun, LoadMethod, CloseApp), SetHook's argument order, the
! Open/Print/Close file syntax and channel number, and Date$()/Time$().

Name ASAP_Hooks_Install
  ASAP_LogFile$ = "C:\Users\CHANGE_ME\AppData\Local\ASAPLabs\gc-agent\cs_events.log"
  SetHook "PreRun", "ASAP_Hook_PreRun"
  SetHook "PostRun", "ASAP_Hook_PostRun"
  SetHook "LoadMethod", "ASAP_Hook_LoadMethod"
  SetHook "CloseApp", "ASAP_Hook_CloseApp"
EndMacro

Name ASAP_Hook_Write
  Parameter Hook$
  Open ASAP_LogFile$ For Append As #31
  Print #31, Date$() + " " + Time$() + Chr$(9) + Hook$ + Chr$(9) + _MethFile$ + Chr$(9) + _DataFile$
  Close #31
EndMacro

Name ASAP_Hook_PreRun
  ASAP_Hook_Write "PreRun"
EndMacro

Name ASAP_Hook_PostRun
  ASAP_Hook_Write "PostRun"
EndMacro

Name ASAP_Hook_LoadMethod
  ASAP_Hook_Write "LoadMethod"
EndMacro

Name ASAP_Hook_CloseApp
  ASAP_Hook_Write "CloseApp"
EndMacro

ASAP_Hooks_Install
```

In `agent/gc_agent/chemstation/poller.py` add `import time` to the imports, and append:

```python
HOOK_KINDS = {"prerun": "pre-run", "postrun": "post-run", "loadmethod": "method-loaded",
              "closeapp": "cs-closed"}
HOOK_READ_MAX = 64 * 1024
HOOK_OFFSET_KEY = "cs_hook_offset"
HOOK_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%d.%m.%Y %H:%M:%S",
                     "%d-%b-%y %H:%M:%S", "%m/%d/%y %H:%M:%S")


class HookLog:
    """The optional hook macro's log (hooks/asap_hooks.mac): one line per
    ChemStation hook, tab-separated: <date time>, <hook>, <_MethFile$>,
    <_DataFile$>. Read from the offset kept in ledger kv (committed by
    commit() once the events are queued); on first sight it starts at the
    end (no history); a shorter file is read again from the start; only
    complete lines are read, at most 64 KiB a call. A time it cannot read is
    the time the line was read."""

    def __init__(self, path, ledger, clock=time.time):
        self.path = str(path)
        self.ledger = ledger
        self.clock = clock
        self._pending = None

    def exists(self):
        return os.path.isfile(self.path)

    def read_new(self):
        self._pending = None
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        raw = self.ledger.get_kv(HOOK_OFFSET_KEY)
        if raw is None:
            self.ledger.set_kv(HOOK_OFFSET_KEY, size)
            return []
        try:
            off = int(raw)
        except ValueError:
            off = 0
        if size < off:
            off = 0
        if size == off:
            return []
        try:
            with open(self.path, "rb") as fh:
                fh.seek(off)
                data = fh.read(HOOK_READ_MAX)
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            if len(data) >= HOOK_READ_MAX:
                self._pending = off + len(data)          # one huge line: skip it
            return []
        self._pending = off + end + 1
        out = []
        for line in data[:end + 1].split(b"\n"):
            ev = self._parse(line.decode("cp1252", "replace").strip("\r\n"))
            if ev is not None:
                out.append(ev)
        return out

    def commit(self):
        if self._pending is not None:
            self.ledger.set_kv(HOOK_OFFSET_KEY, self._pending)
            self._pending = None

    def _parse(self, line):
        parts = line.split("\t")
        if len(parts) < 2:
            return None
        kind = HOOK_KINDS.get(parts[1].strip().replace(" ", "").casefold())
        if kind is None:
            return None
        method = _text(parts[2]) if len(parts) > 2 else None
        data_file = _text(parts[3]) if len(parts) > 3 else None
        return event(self._time(parts[0].strip()), kind, method=method, data_file=data_file,
                     detail="ChemStation hook")

    def _time(self, s):
        for fmt in HOOK_TIME_FORMATS:
            try:
                return time.mktime(time.strptime(s, fmt))
            except (ValueError, OverflowError):
                continue
        return self.clock()
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_hooklog.py tests/agent/test_cs_poller.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/hooks/asap_hooks.mac agent/gc_agent/chemstation/poller.py tests/agent/test_cs_hooklog.py
git commit -m "v9 A: ChemStation hook macro (verify in phase 0) and its log reader" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A26: bridge.py, one owner of the transport, and the heartbeat block

**Files:**
- Create: `agent/gc_agent/chemstation/bridge.py`
- Modify: `tests/agent/test_cs_ops_ast.py` (part 6 of the proof)
- Test: `tests/agent/test_cs_bridge.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_bridge.py`:

```python
"""The bridge (spec §4 Threads), stepped by hand: polling, the heartbeat
block (master §5), events, inventory, reconnects, control requests."""
import pytest

from cs_kit import go, run
from gc_agent import util
from gc_agent.chemstation import bridge as bridge_mod
from gc_agent.chemstation.bridge import BLOCK_KEYS, Bridge, disabled_block
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger

CFG = {"enabled": True, "instrument": 1, "dde_service": "HPCORE", "control_enabled": True,
       "poll_seconds": 5}


class Factory:
    def __init__(self, cs):
        self.cs = cs
        self.services = []

    def __call__(self, service):
        self.services.append(service)
        return self.cs


@pytest.fixture
def make(tmp_path, hub, clock, cs):
    made = {}

    def _make(**cfg):
        consent = {"on": True}
        f = Factory(cs)
        b = Bridge(Ledger(tmp_path / "ledger.db"), client_fn=lambda: HubClient(hub.url, hub.token,
                                                                                timeout=5),
                   cs_cfg=dict(CFG, **cfg), consent_fn=lambda: consent["on"],
                   transport_factory=f, clock=clock, hook_log_path=tmp_path / "cs_events.log",
                   next_timeout=2, win_ini=str(tmp_path / "win.ini"))
        made.update(bridge=b, consent=consent, factory=f)
        return b
    yield _make
    if made:
        made["bridge"].close()


def test_block_keys_are_master_section_5():
    assert BLOCK_KEYS == ("bridge", "service", "cp_status", "acq_status", "acq_status_since",
                          "method_on", "sequence_on", "method", "data_file", "sample",
                          "inst_name", "control_enabled", "run", "abort_supported",
                          "vial_supported", "polled_at")


def test_disabled_block():
    b = disabled_block(True)
    assert set(b) == set(BLOCK_KEYS) and b["bridge"] == "disabled"
    assert b["control_enabled"] is True and b["acq_status"] is None and b["run"] is None
    assert b["vial_supported"] is False and b["abort_supported"] is False


def test_the_block_after_a_poll(make, clock):
    b = make()
    b.step()
    s = b.snapshot()
    assert set(s) == set(BLOCK_KEYS)
    assert {k: s[k] for k in ("bridge", "service", "cp_status", "acq_status", "method_on",
                              "sequence_on", "method", "data_file", "sample", "inst_name",
                              "control_enabled", "run", "abort_supported", "vial_supported")} \
        == {"bridge": "ok", "service": "HPCORE", "cp_status": "READY", "acq_status": "STANDBY",
            "method_on": 0, "sequence_on": 0, "method": "DIESEL.M", "data_file": None,
            "sample": None, "inst_name": "GC2", "control_enabled": True, "run": None,
            "abort_supported": False, "vial_supported": False}
    assert s["acq_status_since"] == util.local_iso(clock())
    assert s["polled_at"] == util.local_iso(clock())


def test_supported_flags_follow_phase0(make, phase0_done):
    b = make()
    b.step()
    assert b.snapshot()["vial_supported"] is True and b.snapshot()["abort_supported"] is True


def test_service_from_win_ini(make, tmp_path):
    (tmp_path / "win.ini").write_text("[PCS,1]\n_DDEOnline=HPCORE1\n", encoding="cp1252")
    b = make(dde_service=None)
    b.step()
    assert b.snapshot()["service"] == "HPCORE1" and b.snapshot()["bridge"] == "ok"


def test_no_service_name_is_no_chemstation(make):
    b = make(dde_service=None)
    b.step()
    assert b.snapshot()["bridge"] == "no-chemstation"
    assert b.detail == "no _DDEOnline for [PCS,1] in win.ini"


def test_chemstation_closed_then_back(make, hub, clock, cs):
    b = make()
    b.step()
    cs.quit()
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "no-chemstation" and b.snapshot()["acq_status"] is None
    assert [e["kind"] for e in hub.cs_events] == ["cs-closed"]
    cs.launch()
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "ok"


def test_dde_error_drops_the_transport(make, clock, cs):
    b = make()
    b.step()
    cs.dde_fault = "error"
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "dde-error" and cs.closes == 1
    cs.dde_fault = None
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "ok"


def test_cp_busy_for_over_a_minute(make, clock, cs):
    b = make()
    cs.set_cp_busy(600)
    b.step()
    clock.advance(61)
    b.step()
    assert b.snapshot()["bridge"] == "cp-busy-stuck"


def _polls(cs):
    return sum(1 for _t, item in cs.requests if item == "ACQSTATUS$")


def test_polls_every_5_s_idle_and_every_2_s_in_flight(make, hub, clock, cs, phase0_done):
    b = make()
    for _ in range(20):
        b.step()
        clock.advance(1)
    assert _polls(cs) == 4
    hub.cs_next_script = [(200, go())]
    b.set_sequence(5)
    for _ in range(60):
        b.step()
        clock.advance(1)
    assert b.snapshot()["run"] == {"id": 417, "state": "running"}
    cs.requests.clear()
    for _ in range(20):
        b.step()
        clock.advance(1)
    assert _polls(cs) == 10


def test_state_events_are_numbered_and_delivered(make, hub, clock, cs):
    b = make()
    b.step()
    cs.start_external_run("MANUAL01", "walk-in")
    clock.advance(5)
    b.step()
    assert [(e["seq"], e["kind"]) for e in hub.cs_events] == [(1, "state"), (2, "external-run")]


def test_a_problem_event_voids_the_lease(make, clock, cs):
    b = make()
    b.step()
    b.runner.lease, b.runner.lease_seq = [run(418)], 5
    cs.start_external_run("MANUAL01", "walk-in")
    clock.advance(5)
    b.step()
    assert b.runner.lease == []


def test_inventory_sent_at_start_and_on_change(make, hub, clock, cs, tmp_path):
    m = tmp_path / "methods"
    (m / "DIESEL.M").mkdir(parents=True)
    cs.meth_path = str(m)
    b = make()
    b.step()
    assert hub.cs_inventories == [["DIESEL.M"]]
    clock.advance(600)
    b.step()
    assert hub.cs_inventories == [["DIESEL.M"]]
    (m / "GASOLINE.M").mkdir()
    clock.advance(600)
    b.step()
    assert hub.cs_inventories == [["DIESEL.M"], ["DIESEL.M", "GASOLINE.M"]]


def test_abort_is_handled_before_other_requests(make, hub, cs, phase0_done):
    b = make()
    b.submit({"id": "csr_load", "op": "load-method", "args": {"method": "GASOLINE.M"}})
    b.submit({"id": "csr_abort", "op": "abort", "args": {}})
    b.step()
    assert [rid for rid, body in hub.cs_control_reports if body["state"] == "accepted"] == \
        ["csr_abort", "csr_load"]


def test_configure_reconnects_on_a_new_service(make, clock, cs):
    b = make()
    b.step()
    b.configure(dict(CFG, dde_service="OTHER"))
    clock.advance(1)
    b.step()
    f = b.transport_factory
    assert f.services == ["HPCORE", "OTHER"] and cs.closes == 1


def test_sequence_and_stuck_minutes_apply_at_the_next_step(make, hub):
    b = make()
    b.set_sequence(5)
    b.set_stuck_minutes(15)
    assert b.runner.seq_id is None
    b.step()
    assert b.runner.seq_id == 5 and b.runner.stuck_minutes == 15
    assert hub.cs_next_calls and hub.cs_next_calls[0][0] == 5


def test_hook_log_events_and_no_duplicates(make, hub, clock, cs, tmp_path):
    log_path = tmp_path / "cs_events.log"
    log_path.write_bytes(b"")
    b = make()
    b.step()
    cs.method = "GASOLINE.M"
    with open(str(log_path), "ab") as fh:
        fh.write(b"2026-12-01 09:00:00\tLoadMethod\tGASOLINE.M\t\r\n")
    clock.advance(5)
    b.step()
    assert [e["kind"] for e in hub.cs_events] == ["method-loaded"]
    assert hub.cs_events[0]["detail"] == "ChemStation hook"


def test_busy_and_snapshot_is_a_copy(make, hub, cs, phase0_done):
    b = make()
    b.step()
    s = b.snapshot()
    s["bridge"] = "x"
    assert b.snapshot()["bridge"] == "ok" and b.busy() is False
```

Append to `tests/agent/test_cs_ops_ast.py`:

```python
def _builds_a_string(node):
    for n in ast.walk(node):
        if isinstance(n, ast.JoinedStr):
            return True
        if (isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Mod, ast.Add))
                and any(isinstance(s, ast.Constant) and isinstance(s.value, str)
                        for s in (n.left, n.right))):
            return True
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("format", "join", "replace")):
            return True
    return False


@pytest.mark.parametrize("name", ["runner.py", "executor.py", "bridge.py"])
def test_no_built_string_is_handed_to_ops(name):
    """Part 6: the runner, executor and bridge pass ops only names,
    attributes, subscripts and constants, never a string they built."""
    tree = _tree(CS / name)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
             and n.func.value.id == "ops"]
    assert calls, name
    for c in calls:
        for a in list(c.args) + [k.value for k in c.keywords]:
            assert not _builds_a_string(a), "%s:%d passes a built string to ops" % (name, c.lineno)
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_bridge.py tests/agent/test_cs_ops_ast.py -q`
Expected: FAIL — `ImportError: cannot import name 'bridge'` (and the AST part 6 fails for `bridge.py`, which does not exist yet).

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/bridge.py`:

```python
"""The bridge (spec §4 Threads): one thread owns the DDE transport (a DDEML
instance belongs to the thread that made it) and runs the poller, the
runner and the executor's ops. The control thread hands it requests
through a priority queue (an abort first). snapshot() is the heartbeat's
chemstation block (master §5). Tests drive step(); start() runs it on its
own thread, every STEP_S or at once when a request arrives."""
from __future__ import annotations

import itertools
import logging
import queue
import threading
import time

from .. import util
from . import ops, probe
from .executor import Executor
from .outbox import Outbox, RunStore
from .poller import PROBLEM_KINDS, HookLog, Watcher, list_methods, read_status
from .runner import Runner
from .transport import DdeError, DdeNoServer

log = logging.getLogger("gc_agent.chemstation.bridge")

BLOCK_KEYS = ("bridge", "service", "cp_status", "acq_status", "acq_status_since", "method_on",
              "sequence_on", "method", "data_file", "sample", "inst_name", "control_enabled",
              "run", "abort_supported", "vial_supported", "polled_at")
STATUS_KEYS = ("cp_status", "acq_status", "method_on", "sequence_on", "method", "data_file",
               "sample", "inst_name")
STEP_S = 0.5
IN_FLIGHT_POLL_S = 2.0
INVENTORY_EVERY_S = 600
INVENTORY_RETRY_S = 30
RECONNECT_START_S = 5
RECONNECT_MAX_S = 60
CP_BUSY_STUCK_S = 60
MAX_TEXT = 200
_UNSET = object()


def disabled_block(control_enabled):
    """The block a v9 agent sends while chemstation.enabled is off."""
    b = dict.fromkeys(BLOCK_KEYS)
    b["bridge"] = "disabled"
    b["control_enabled"] = bool(control_enabled)
    b["abort_supported"] = ops.supported("abort")
    b["vial_supported"] = ops.supported("run-vial")
    return b


def _dde_factory(service):
    from .dde import DdeTransport
    return DdeTransport(service)


class Bridge:
    def __init__(self, ledger, client_fn, cs_cfg, consent_fn, transport_factory=None,
                 clock=time.time, hook_log_path=None, request_heartbeat=None,
                 next_timeout=None, win_ini=None):
        self.ledger = ledger
        self.client_fn = client_fn
        self.consent_fn = consent_fn
        self.transport_factory = transport_factory or _dde_factory
        self.clock = clock
        self.win_ini = win_ini
        self.cfg = dict(cs_cfg)
        self.transport = None
        self.service = None
        self.state = "no-chemstation"
        self.detail = None
        self.status = None
        self.polled_at = None
        self._next_poll = 0.0
        self._reconnect = 0
        self._next_inventory = 0.0
        self._inventory = None
        self._lock = threading.Lock()
        self._pending_cfg = None
        self._pending_seq = _UNSET
        self._pending_stuck = _UNSET
        self._queue = queue.PriorityQueue()
        self._counter = itertools.count()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self.outbox = Outbox(ledger, clock=clock)
        self.runs = RunStore(ledger, clock=clock)
        self.watcher = Watcher(clock)
        self.hook = HookLog(hook_log_path, ledger, clock=clock) if hook_log_path else None
        kw = {"next_timeout": next_timeout} if next_timeout else {}
        self.runner = Runner(self.outbox, self.runs, client_fn=client_fn,
                             transport_fn=lambda: self.transport, consent_fn=consent_fn,
                             block_fn=self.block, busy_for_fn=self.watcher.busy_for,
                             clock=clock, **kw)
        self.outbox.on_try = self.runner.note_try
        self.executor = Executor(self.outbox, self.runner, client_fn=client_fn,
                                 transport_fn=lambda: self.transport, consent_fn=consent_fn,
                                 block_fn=self.block, clock=clock,
                                 request_heartbeat=request_heartbeat)
        self._block = self.block()

    # ── from other threads ────────────────────────────────────────────────
    def submit(self, req):
        """A control request from the control thread (an abort jumps ahead)."""
        pri = 0 if isinstance(req, dict) and req.get("op") == "abort" else 1
        self._queue.put((pri, next(self._counter), req))
        self._wake.set()

    def set_sequence(self, seq_id):
        with self._lock:
            self._pending_seq = seq_id
        self._wake.set()

    def set_stuck_minutes(self, minutes):
        with self._lock:
            self._pending_stuck = minutes

    def configure(self, cs_cfg):
        with self._lock:
            self._pending_cfg = dict(cs_cfg)

    def snapshot(self):
        """The heartbeat's chemstation block (a copy; any thread)."""
        with self._lock:
            return dict(self._block)

    def busy(self):
        """A run is held or in flight (self-update waits; any thread)."""
        return self.runs.in_flight() is not None

    # ── the block ─────────────────────────────────────────────────────────
    def block(self):
        st = self.status or {}
        b = dict.fromkeys(BLOCK_KEYS)
        b["bridge"] = self.state
        b["service"] = self.service
        for k in STATUS_KEYS:
            b[k] = st.get(k)
        since = self.watcher.acq_since
        b["acq_status_since"] = util.local_iso(since) if since is not None and self.status else None
        b["control_enabled"] = bool(self.consent_fn())
        b["run"] = self.runner.run_block()
        b["abort_supported"] = ops.supported("abort")
        b["vial_supported"] = ops.supported("run-vial")
        b["polled_at"] = util.local_iso(self.polled_at) if self.polled_at is not None else None
        for k, v in b.items():
            if isinstance(v, str):
                b[k] = v[:MAX_TEXT]
        return b

    # ── one pass (the bridge thread) ──────────────────────────────────────
    def step(self):
        now = self.clock()
        self._apply_pending()
        if self.transport is None and now >= self._next_poll:
            self._connect()                  # so a request in the queue can run at once
        self._drain_requests()
        if now >= self._next_poll:
            self._poll(now)
        self.executor.step(self.status)
        self.runner.step(self.status)
        if now >= self._next_inventory:
            self._send_inventory(now)
        client = self.client_fn()
        if client is not None and self.outbox.pending():
            self.outbox.deliver(client)
        b = self.block()
        with self._lock:
            self._block = b

    def _apply_pending(self):
        with self._lock:
            cfg, self._pending_cfg = self._pending_cfg, None
            seq, self._pending_seq = self._pending_seq, _UNSET
            stuck, self._pending_stuck = self._pending_stuck, _UNSET
        if cfg is not None:
            before = (self.cfg.get("instrument"), self.cfg.get("dde_service"))
            self.cfg = cfg
            if (cfg.get("instrument"), cfg.get("dde_service")) != before:
                log.info("ChemStation settings changed; reconnecting")
                self._drop_transport()
                self._next_poll = 0.0
        if seq is not _UNSET:
            self.runner.set_sequence(seq)
        if stuck is not _UNSET:
            self.runner.set_stuck_minutes(stuck)

    def _drain_requests(self):
        while True:
            try:
                _pri, _n, req = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                self.executor.handle(req)
            except Exception:
                log.exception("a control request failed")

    def _poll(self, now):
        in_flight = self.runs.in_flight() is not None
        self._next_poll = now + (IN_FLIGHT_POLL_S if in_flight
                                 else float(self.cfg.get("poll_seconds") or 5))
        events = []
        t = self._connect()
        if t is None:
            events = self._lost(now, None)
        else:
            try:
                st = read_status(t)
            except DdeNoServer as exc:
                events = self._lost(now, "no-chemstation", exc)
            except DdeError as exc:
                events = self._lost(now, "dde-error", exc)
            else:
                events = self._observe(now, st)
        hook_live = self.hook is not None and self.hook.exists()
        if hook_live:
            events = events + self.hook.read_new()
        if events:
            self.outbox.add_events(events)
            problems = sorted({e["kind"] for e in events if e["kind"] in PROBLEM_KINDS})
            if problems:
                self.runner.void_lease("run problem: %s" % ", ".join(problems))
        if hook_live:
            self.hook.commit()

    def _observe(self, now, st):
        self.status = st
        self.polled_at = now
        self._reconnect = 0
        self.watcher.emit_method_and_close = not (self.hook is not None and self.hook.exists())
        events = self.watcher.observe(st, owns_run=self.runner.owns_run(),
                                      holds_go=self.runner.holds_go(),
                                      stuck_minutes=self.runner.stuck_minutes)
        state = "cp-busy-stuck" if self.watcher.busy_for() > CP_BUSY_STUCK_S else "ok"
        if state != self.state:
            log.info("ChemStation bridge: %s", state)
        self.state = state
        self.detail = None
        return events

    def _lost(self, now, state, exc=None):
        if state is not None:
            if state != self.state:
                log.warning("ChemStation bridge: %s (%s)", state, exc)
            self.state = state
            self.detail = str(exc)[:MAX_TEXT] if exc is not None else None
            self._drop_transport()
        self.status = None
        self._reconnect = (RECONNECT_START_S if not self._reconnect
                           else min(self._reconnect * 2, RECONNECT_MAX_S))
        self._next_poll = now + self._reconnect
        self.watcher.emit_method_and_close = not (self.hook is not None and self.hook.exists())
        return self.watcher.observe(None)

    def _connect(self):
        if self.transport is not None:
            return self.transport
        service = self.cfg.get("dde_service") or probe.dde_service_from_win_ini(
            self.cfg.get("instrument", 1), path=self.win_ini)
        self.service = service
        if not service:
            self.state = "no-chemstation"
            self.detail = "no _DDEOnline for [PCS,%s] in win.ini" % self.cfg.get("instrument")
            return None
        try:
            self.transport = self.transport_factory(service)
        except DdeError as exc:
            self.state = "dde-error"
            self.detail = str(exc)[:MAX_TEXT]
            return None
        return self.transport

    def _drop_transport(self):
        t, self.transport = self.transport, None
        if t is not None:
            try:
                t.close()
            except Exception:
                log.exception("closing the DDE transport failed")

    def _send_inventory(self, now):
        names = list_methods((self.status or {}).get("meth_path"))
        if names is None:
            self._next_inventory = now + INVENTORY_RETRY_S
            return
        self._next_inventory = now + INVENTORY_EVERY_S
        if names != self._inventory:
            self.outbox.add_inventory(names)
            self._inventory = names

    def close(self):
        """Release the transport (step-driven use; the thread does it itself)."""
        self._drop_transport()

    # ── the thread ────────────────────────────────────────────────────────
    def start(self):
        self._thread = threading.Thread(target=self._run, name="gc-agent-chemstation",
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=15.0):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        log.info("ChemStation bridge started (instrument %s)", self.cfg.get("instrument"))
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("unexpected error in the ChemStation bridge")
            self._wake.wait(STEP_S)
            self._wake.clear()
        self._drop_transport()
        log.info("ChemStation bridge stopped")
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_bridge.py tests/agent/test_cs_ops_ast.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/bridge.py tests/agent/test_cs_bridge.py tests/agent/test_cs_ops_ast.py
git commit -m "v9 A: bridge (owns the transport, heartbeat block, events, inventory, abort first)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A27: control.py and the two threads

**Files:**
- Create: `agent/gc_agent/chemstation/control.py`
- Test: `tests/agent/test_cs_control.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_control.py`:

```python
"""The control thread long-polls and hands requests to the bridge; the bridge
thread runs them (spec §4 Threads)."""
import threading
import time

from fakes.fake_chemstation import FakeChemStation
from gc_agent.chemstation.bridge import Bridge
from gc_agent.chemstation.control import ControlPoller
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger


def _wait(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def test_once(hub):
    got = []
    c = HubClient(hub.url, hub.token, timeout=5)
    p = ControlPoller(lambda: c, got.append)
    assert p.once() == "empty" and hub.requests[-1].path.endswith("control?wait=25")
    hub.cs_control_queue.append({"id": "csr_1", "op": "wake", "args": {}})
    assert p.once() == "request" and got == [{"id": "csr_1", "op": "wake", "args": {}}]
    assert ControlPoller(lambda: None, got.append).once() == "no-client"


def test_errors_back_off_5_to_120(hub):
    c = HubClient(hub.url, hub.token, timeout=5)
    p = ControlPoller(lambda: c, lambda r: None)
    hub.legacy_v8 = True                                  # an old hub: 401
    delays = []
    for _ in range(7):
        assert p.once() == "retry"
        delays.append(p.backoff)
    assert delays == [5, 10, 20, 40, 80, 120, 120]
    hub.legacy_v8 = False
    hub.raw_script.append((200, {"Content-Type": "application/json"}, b'{"request": "x"}'))
    assert p.once() == "retry"
    assert p.once() == "empty" and p.backoff == 0
    hub.go_down("refused")
    assert p.once() == "retry"


def test_the_threads_run_a_wake_end_to_end(tmp_path, hub):
    cs = FakeChemStation(time.time)
    client = HubClient(hub.url, hub.token, timeout=5)
    b = Bridge(Ledger(tmp_path / "ledger.db"), client_fn=lambda: client,
               cs_cfg={"enabled": True, "instrument": 1, "dde_service": "HPCORE",
                       "control_enabled": True, "poll_seconds": 5},
               consent_fn=lambda: True, transport_factory=lambda s: cs).start()
    stop = threading.Event()
    p = ControlPoller(lambda: client, b.submit, wait_s=1)
    th = p.start(stop)
    hub.cs_control_queue.append({"id": "csr_wake", "op": "wake", "args": {}})
    try:
        assert _wait(lambda: [s["state"] for _r, s in hub.cs_control_reports]
                     == ["accepted", "done"])
        assert _wait(lambda: b.snapshot()["bridge"] == "ok")
    finally:
        stop.set()
        b.stop()
        th.join(10)
    assert not th.is_alive() and not b._thread.is_alive()
    assert cs.closes == 1 and cs.executed == []
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_control.py -q`
Expected: FAIL — `ImportError: cannot import name 'control'`.

- [ ] **Step 3: Implement** — `agent/gc_agent/chemstation/control.py`:

```python
"""The control thread (spec §4 Threads): long-polls
GET /api/agent/chemstation/control?wait=25 (read timeout 35 s) and hands each
request to the bridge (``submit``). HTTP only; it never touches ChemStation.
Errors (an old hub's 401, a network error, a bad body) back off 5 s doubling
to 120 s."""
from __future__ import annotations

import logging
import threading

from ..client import CONTROL_WAIT_S, NetworkError

log = logging.getLogger("gc_agent.chemstation.control")

BACKOFF_START = 5
BACKOFF_MAX = 120


class ControlPoller:
    def __init__(self, client_fn, submit, wait_s=CONTROL_WAIT_S):
        self.client_fn = client_fn
        self.submit = submit
        self.wait_s = wait_s
        self.backoff = 0
        self.last_error = None

    def once(self):
        """One long-poll: 'request', 'empty', 'no-client' or 'retry'."""
        client = self.client_fn()
        if client is None:
            return "no-client"
        try:
            r = client.cs_control_wait(self.wait_s)
        except NetworkError as exc:
            return self._fail("network error: %s" % exc)
        if r.status == 204:
            self._ok()
            return "empty"
        if r.status == 200 and isinstance(r.json, dict) and isinstance(r.json.get("request"), dict):
            self._ok()
            self.submit(r.json["request"])
            return "request"
        return self._fail("HTTP %d: %s" % (r.status, r.error_text()))

    def _ok(self):
        self.backoff = 0
        self.last_error = None

    def _fail(self, why):
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        if why != self.last_error:
            log.warning("control long-poll: %s; retrying in %d s", why, self.backoff)
        self.last_error = why
        return "retry"

    def run(self, stop_event):
        while not stop_event.is_set():
            try:
                out = self.once()
            except Exception:
                log.exception("unexpected error in the control long-poll")
                out = self._fail("unexpected error")
            if out in ("retry", "no-client"):
                stop_event.wait(self.backoff or BACKOFF_START)

    def start(self, stop_event):
        th = threading.Thread(target=self.run, args=(stop_event,), name="gc-agent-control",
                              daemon=True)
        th.start()
        return th
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_control.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/chemstation/control.py tests/agent/test_cs_control.py
git commit -m "v9 A: control long-poll thread hands requests to the bridge thread" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A28: config.py, the chemstation block and cs_config from the hub

**Files:**
- Modify: `agent/gc_agent/config.py`
- Test: `tests/agent/test_cs_config.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_config.py`:

```python
import json

import pytest

from gc_agent import config

HUB = {"enabled": True, "instrument": 2, "dde_service": "HPCORE2"}


def _good(tmp_path, **kw):
    d = {"hub_url": "http://h:5560", "token": "t", "watch_dir": str(tmp_path)}
    d.update(kw)
    return d


def _file(tmp_path, **kw):
    p = tmp_path / "agent.json"
    p.write_text(json.dumps(_good(tmp_path, **kw)), encoding="utf-8")
    return p


def test_defaults():
    assert config.CS_DEFAULTS == {"enabled": False, "instrument": 1, "dde_service": None,
                                  "control_enabled": False, "poll_seconds": 5}


def test_validate_fills_and_merges_the_block(tmp_path):
    assert config.validate(_good(tmp_path))["chemstation"] == config.CS_DEFAULTS
    cfg = config.validate(_good(tmp_path, chemstation={"enabled": True, "extra": 1}))
    assert cfg["chemstation"] == dict(config.CS_DEFAULTS, enabled=True, extra=1)
    a = config.validate(_good(tmp_path))
    a["chemstation"]["enabled"] = True
    assert config.CS_DEFAULTS["enabled"] is False                  # never shared


@pytest.mark.parametrize("key,value", [("enabled", "yes"), ("control_enabled", 1),
                                       ("instrument", 0), ("instrument", 9),
                                       ("instrument", True), ("dde_service", "bad|x"),
                                       ("dde_service", ""), ("poll_seconds", 0),
                                       ("poll_seconds", 61), ("poll_seconds", "5")])
def test_a_bad_block_never_fails_validate(tmp_path, key, value):
    cfg = config.validate(_good(tmp_path, chemstation={key: value}))
    with pytest.raises(config.ConfigError) as ei:
        config.chemstation(cfg)
    assert "chemstation." + key in str(ei.value)


def test_a_block_that_is_not_an_object(tmp_path):
    cfg = config.validate(_good(tmp_path, chemstation=[1]))
    with pytest.raises(config.ConfigError):
        config.chemstation(cfg)


def test_apply_cs_config_writes_three_keys_only(tmp_path):
    p = _file(tmp_path, chemstation={"control_enabled": True, "poll_seconds": 3}, paused=True)
    assert config.apply_cs_config(p, dict(HUB, control_enabled=False, stuck_minutes=12)) is True
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["chemstation"] == {"enabled": True, "instrument": 2, "dde_service": "HPCORE2",
                                  "control_enabled": True, "poll_seconds": 3}
    assert raw["paused"] is True and raw["token"] == "t"
    assert config.apply_cs_config(p, HUB) is False


@pytest.mark.parametrize("bad", [None, [], {"enabled": True, "instrument": 1},
                                 dict(HUB, instrument=9), dict(HUB, dde_service="a|b"),
                                 dict(HUB, enabled="yes"), dict(HUB, instrument="2")])
def test_apply_cs_config_refuses_bad_values_and_leaves_the_file(tmp_path, bad):
    p = _file(tmp_path)
    before = p.read_bytes()
    with pytest.raises(config.ConfigError):
        config.apply_cs_config(p, bad)
    assert p.read_bytes() == before


def test_set_chemstation_key(tmp_path):
    p = _file(tmp_path)
    config.set_chemstation_key(p, "control_enabled", True)
    assert json.loads(p.read_text())["chemstation"]["control_enabled"] is True
    with pytest.raises(config.ConfigError):
        config.set_chemstation_key(p, "something", True)
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_config.py -q`
Expected: FAIL — `AttributeError: module 'gc_agent.config' has no attribute 'CS_DEFAULTS'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/config.py`:

Change the import line `from . import util` to:

```python
from . import util
from .chemstation import rules
```

After the `DEFAULTS = {…}` dict add:

```python
# spec §4 Config: all off by default. The hub may set enabled/instrument/
# dde_service (cs_config); only the person at the PC sets control_enabled.
CS_DEFAULTS = {"enabled": False, "instrument": 1, "dde_service": None,
               "control_enabled": False, "poll_seconds": 5}
CS_FROM_HUB = ("enabled", "instrument", "dde_service")
```

In `validate()`, replace the final `return cfg` with:

```python
    cs = cfg.get("chemstation")
    if cs is None:
        cfg["chemstation"] = dict(CS_DEFAULTS)
    elif isinstance(cs, dict):
        try:
            cfg["chemstation"] = chemstation(cfg)
        except ConfigError:
            pass        # kept as written: chemstation() names it and the bridge stays off
    return cfg
```

Append to the module:

```python
def chemstation(cfg):
    """The validated ``chemstation`` block of *cfg* (defaults filled; unknown
    keys kept). Raises ConfigError naming every bad field. A bad block never
    fails validate(): the agent keeps uploading and the bridge stays off."""
    raw = cfg.get("chemstation") if isinstance(cfg, dict) else None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("agent.json: bad chemstation (must be an object)")
    cs = dict(CS_DEFAULTS)
    cs.update(raw)
    bad = []
    for key in ("enabled", "control_enabled"):
        if not isinstance(cs[key], bool):
            bad.append("chemstation.%s (must be true or false)" % key)
    if not rules.valid_instrument_number(cs["instrument"]):
        bad.append("chemstation.instrument (must be a whole number 1-8)")
    if not rules.valid_dde_service(cs["dde_service"]):
        bad.append("chemstation.dde_service (null, or up to 64 letters, digits, space, _ . -)")
    if not _is_num(cs["poll_seconds"]) or not 1 <= cs["poll_seconds"] <= 60:
        bad.append("chemstation.poll_seconds (must be a number 1-60)")
    if bad:
        raise ConfigError("agent.json: bad " + "; ".join(bad))
    return cs


def _same(a, b):
    return type(a) is type(b) and a == b


def apply_cs_config(path, cs_config):
    """Write the hub's cs_config into agent.json: only enabled, instrument and
    dde_service (never control_enabled or poll_seconds; other keys ignored).
    Raises ConfigError (file untouched) unless all three are present and
    valid. Returns True when the file changed."""
    if not isinstance(cs_config, dict):
        raise ConfigError("cs_config must be an object")
    missing = [k for k in CS_FROM_HUB if k not in cs_config]
    if missing:
        raise ConfigError("cs_config lacks %s" % ", ".join(missing))
    new = {k: cs_config[k] for k in CS_FROM_HUB}
    if (not isinstance(new["enabled"], bool) or not rules.valid_instrument_number(new["instrument"])
            or not rules.valid_dde_service(new["dde_service"])):
        raise ConfigError("cs_config has a bad value: %r" % (new,))
    raw = read_raw(path)
    cur = raw.get("chemstation")
    cur = dict(cur) if isinstance(cur, dict) else {}
    if all(k in cur and _same(cur[k], new[k]) for k in CS_FROM_HUB) and set(CS_DEFAULTS) <= set(cur):
        return False
    merged = dict(CS_DEFAULTS)
    merged.update(cur)
    merged.update(new)
    raw["chemstation"] = merged
    save(path, raw)
    return True


def set_chemstation_key(path, key, value):
    """Set one chemstation key (the tray's Allow remote control), keeping the rest."""
    if key not in CS_DEFAULTS:
        raise ConfigError("unknown chemstation key %r" % (key,))
    raw = read_raw(path)
    cs = raw.get("chemstation")
    cs = dict(cs) if isinstance(cs, dict) else dict(CS_DEFAULTS)
    cs[key] = value
    raw["chemstation"] = cs
    save(path, raw)
```

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_config.py tests/agent/test_agent_config.py tests/agent/test_agent_tray.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/config.py tests/agent/test_cs_config.py
git commit -m "v9 A: agent.json chemstation block, cs_config from the hub (never consent)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A29: The sender tags a run's CDF with X-GC-Run

**Files:**
- Modify: `agent/gc_agent/sender.py`
- Test: `tests/agent/test_cs_sender.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_sender.py`:

```python
"""Spec §8: a CDF whose stem is a run's data file, or that sits inside
<data_file>.D, is uploaded with X-GC-Run (and X-GC-Run-Folder for the
folder case, contract note 10)."""
import hashlib
import os

from gc_agent.chemstation.outbox import RunStore
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger
from gc_agent.sender import Sender

RUN = {"id": 417, "vial": 13, "name": "40329", "kind": "sample", "method": "DIESEL.M",
       "data_file": "GC2_R000417", "instrument_name": "GC2"}


def _setup(tmp_path, hub, clock, run_for=None):
    lg = Ledger(tmp_path / "ledger.db")
    rs = RunStore(lg, clock=clock)
    rs.begin(RUN, seq_id=5)
    s = Sender(lg, HubClient(hub.url, hub.token, timeout=5), clock=clock,
               run_for=rs.run_for_cdf if run_for is None else run_for)
    return lg, s


def _queue(lg, path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(str(path), (1000, 1000))
    st = os.stat(str(path))
    lg.add_queued(str(path), st.st_size, st.st_mtime_ns, hashlib.sha256(data).hexdigest())


def test_stem_match(tmp_path, hub, clock):
    lg, s = _setup(tmp_path, hub, clock)
    _queue(lg, tmp_path / "w" / "GC2_R000417.CDF", b"one")
    assert s.send_next() == "sent"
    req = hub.by_path("/api/ingest")[-1]
    assert req.header("X-GC-Run") == "417" and req.header("X-GC-Run-Folder") is None


def test_inside_the_d_folder(tmp_path, hub, clock):
    lg, s = _setup(tmp_path, hub, clock)
    _queue(lg, tmp_path / "w" / "GC2_R000417.D" / "FID1A.CDF", b"two")
    s.send_next()
    req = hub.by_path("/api/ingest")[-1]
    assert req.header("X-GC-Run") == "417" and req.header("X-GC-Run-Folder") == "GC2_R000417.D"


def test_other_files_carry_no_header(tmp_path, hub, clock):
    lg, s = _setup(tmp_path, hub, clock)
    _queue(lg, tmp_path / "w" / "40329.CDF", b"three")
    s.send_next()
    assert hub.by_path("/api/ingest")[-1].header("X-GC-Run") is None


def test_a_failing_lookup_still_sends(tmp_path, hub, clock):
    def boom(path):
        raise RuntimeError("db locked")
    lg, s = _setup(tmp_path, hub, clock, run_for=boom)
    _queue(lg, tmp_path / "w" / "GC2_R000417.CDF", b"four")
    assert s.send_next() == "sent"
    assert hub.by_path("/api/ingest")[-1].header("X-GC-Run") is None


def test_without_run_for_the_sender_is_unchanged(tmp_path, hub, clock):
    lg = Ledger(tmp_path / "ledger.db")
    s = Sender(lg, HubClient(hub.url, hub.token, timeout=5), clock=clock)
    _queue(lg, tmp_path / "w" / "GC2_R000417.CDF", b"five")
    assert s.send_next() == "sent" and s.run_for is None
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_sender.py -q`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'run_for'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/sender.py`:

Replace `def __init__(self, ledger, client, clock=time.time, max_bytes=MAX_BYTES):` and its first line with:

```python
    def __init__(self, ledger, client, clock=time.time, max_bytes=MAX_BYTES, run_for=None):
        self.run_for = run_for       # path -> (run_id, folder) | None (spec §8, X-GC-Run)
        self.ledger = ledger
```

(the remaining lines of `__init__` stay). In `send_next`, replace:

```python
        try:
            r = self.client.ingest(e.path, data, sha, e.mtime_ns / 1e9)
        except NetworkError as exc:
```

with:

```python
        run = None
        if self.run_for is not None:
            try:
                run = self.run_for(e.path)
            except Exception as exc:
                log.warning("cannot look up the run for %s: %s", e.path, exc)
        kw = {"run_id": run[0], "run_folder": run[1]} if run else {}
        try:
            r = self.client.ingest(e.path, data, sha, e.mtime_ns / 1e9, **kw)
        except NetworkError as exc:
```

Add to the module docstring: `A CDF of a run this agent started (its stem is the run's data file, or it sits in <data_file>.D) carries X-GC-Run (spec §8).`

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_sender.py tests/agent/test_agent_sender.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/sender.py tests/agent/test_cs_sender.py
git commit -m "v9 A: uploads of a run's CDF carry X-GC-Run" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A30: core.py runs the bridge

**Files:**
- Modify: `agent/gc_agent/core.py`, `tests/agent/test_agent_core.py`
- Test: `tests/agent/test_cs_core.py`

- [ ] **Step 1: Write the failing test** — in `tests/agent/test_agent_core.py`, change the `HB_KEYS` set to:

```python
HB_KEYS = {"version", "package_sha256", "state", "queue_size", "rejected_count", "last_file",
           "last_error", "host", "agent_time", "results_seq", "chemstation"}
```

and add as the last line of `test_heartbeat_payload_has_exactly_the_contract_keys`:

```python
    assert hb["chemstation"]["bridge"] == "disabled" and hb["chemstation"]["run"] is None
```

`tests/agent/test_cs_core.py`:

```python
"""core.py and the bridge: the heartbeat block, cs_config, cs_sequence, the
self-update wait, tray actions (spec §4)."""
import json
import os

import pytest

from cs_kit import go
from gc_agent import config
from gc_agent.chemstation.outbox import RunStore
from gc_agent.core import Agent


def _root(tmp_path, hub, **cs):
    root = tmp_path / "root"
    (root / "watch").mkdir(parents=True)
    cfg = {"hub_url": hub.url, "token": hub.token, "watch_dir": str(root / "watch"),
           "stable_seconds": 0, "poll_seconds": 1}
    if cs:
        cfg["chemstation"] = cs
    config.save(root / "agent.json", cfg)
    return root


def _agent(root, clock, cs, running_dir=None, threads=False):
    return Agent(str(root), running_dir=str(running_dir or root / "dev"), clock=clock,
                 cs_transport_factory=lambda service: cs, cs_threads=threads)


def _raw(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))


def test_cs_config_from_the_hub_turns_the_bridge_on_but_never_consent(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub)
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE",
                     "control_enabled": True}
    a = _agent(root, clock, cs)
    a.tick()
    assert _raw(root)["chemstation"]["enabled"] is True
    assert _raw(root)["chemstation"]["control_enabled"] is False
    assert a.bridge is not None and a.snapshot()["chemstation_enabled"] is True
    a.bridge.step()
    clock.advance(31)
    a.tick()
    block = hub.heartbeats[-1]["chemstation"]
    assert block["bridge"] == "ok" and block["acq_status"] == "STANDBY"
    assert block["control_enabled"] is False
    hub.cs_config = {"enabled": False, "instrument": 1, "dde_service": "HPCORE"}
    clock.advance(31)
    a.tick()
    assert a.bridge is None and hub.heartbeats[-1]["chemstation"]["bridge"] == "ok"
    clock.advance(31)
    a.tick()
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"


def test_cs_sequence_and_stuck_minutes_reach_the_runner(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    hub.cs_sequence = {"id": 5}
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE",
                     "stuck_minutes": 15}
    a = _agent(root, clock, cs)
    a.tick()
    a.bridge.step()
    assert hub.cs_next_calls and hub.cs_next_calls[0][0] == 5
    assert a.bridge.runner.stuck_minutes == 15
    hub.cs_sequence = None
    clock.advance(31)
    a.tick()
    a.bridge.step()
    assert a.bridge.runner.seq_id is None


@pytest.mark.parametrize("seq", [{"id": True}, {"id": "5"}, {"id": 0}, [5], 5])
def test_a_malformed_cs_sequence_is_none(tmp_path, hub, clock, cs, seq):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    hub.cs_sequence = seq
    a = _agent(root, clock, cs)
    a.tick()
    a.bridge.step()
    assert hub.cs_next_calls == []


def test_a_bad_chemstation_block_keeps_uploads_going(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, instrument=9)
    (root / "watch" / "a.CDF").write_bytes(b"CDF")
    os.utime(str(root / "watch" / "a.CDF"), (1000, 1000))
    a = _agent(root, clock, cs)
    a.tick()
    assert a.state() == "idle" and a.bridge is None
    assert a.ledger.counts()["sent"] == 1
    assert "chemstation.instrument" in a.last_error()
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"


def test_self_update_waits_for_a_run_in_flight(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    vd = root / "versions" / "v1"
    vd.mkdir(parents=True)
    (vd / "PACKAGE_SHA256").write_text("a" * 64)
    (vd / "VERSION").write_text("v1\n")
    (root / "current.txt").write_text("v1\n")
    hub.package_version, hub.package_zip = "v2", b"not a zip"
    a = _agent(root, clock, cs, running_dir=vd)
    rs = RunStore(a.ledger, clock=clock)
    rs.begin(go()["run"], seq_id=5)
    rs.set_phase("GC2_R000417", "running")
    a.tick()
    assert hub.by_path("/api/agent/package") == []
    rs.set_phase("GC2_R000417", "ended")
    clock.advance(1)
    a.tick()
    assert len(hub.by_path("/api/agent/package")) == 1


def test_request_heartbeat_sends_one_now(tmp_path, hub, clock, cs):
    a = _agent(_root(tmp_path, hub), clock, cs)
    a.tick()
    n = len(hub.heartbeats)
    a.request_heartbeat()
    a.tick()
    assert len(hub.heartbeats) == n + 1


def test_tray_allows_and_denies_remote_control_and_the_hub_cannot(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    a = _agent(root, clock, cs)
    a.tick()
    a.request("allow-remote-control")
    a.tick()
    assert _raw(root)["chemstation"]["control_enabled"] is True
    assert a.snapshot()["control_enabled"] is True
    a.request("deny-remote-control")
    a.tick()
    assert _raw(root)["chemstation"]["control_enabled"] is False
    hub.commands = ["allow-remote-control"]
    clock.advance(31)
    a.tick()
    assert _raw(root)["chemstation"]["control_enabled"] is False


def test_quit_stops_the_threads(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    a = _agent(root, clock, cs, threads=True)
    a.tick()
    th = a.bridge._thread
    assert th.is_alive()
    a.request("quit")
    assert a.run() == 0
    assert a.bridge is None and not th.is_alive()
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_core.py tests/agent/test_agent_core.py -q`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'cs_transport_factory'`, and the heartbeat lacks `chemstation`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/core.py`:

(a) Add to the imports (after `from .sender import Sender`):

```python
from .chemstation.bridge import Bridge, disabled_block
from .chemstation.control import ControlPoller
from .chemstation.outbox import RunStore
```

(b) Change the constructor's signature to:

```python
    def __init__(self, root, running_dir, clock=time.time, hostname=None,
                 cs_transport_factory=None, cs_threads=True):
```

and insert, right before `self._load_config(initial=True)`:

```python
        # the ChemStation bridge (spec §4): on when agent.json chemstation.enabled
        self.cs_transport_factory = cs_transport_factory
        self.cs_threads = cs_threads
        self.bridge = None
        self.control = None
        self._control_stop = None
        self._bridge_cfg = None
        self.cs_error = None
        self._hb_now = threading.Event()
        self.sender.run_for = RunStore(self.ledger, clock=clock).run_for_cdf
```

(c) In `last_error`, change the tuple's last element line from

```python
                  self.hb_error, ("mirror: " + self.mirror_error) if self.mirror_error else None):
```

to

```python
                  self.hb_error, ("mirror: " + self.mirror_error) if self.mirror_error else None,
                  self.cs_error):
```

(d) Replace the whole `snapshot` method with:

```python
    def snapshot(self):
        c = self.ledger.counts()
        consent = self._consent()
        return {"version": self.version, "state": self.state(), "queued": c["queued"],
                "rejected": c["rejected"], "last_sent": self.last_file(),
                "mirror_seq": self.ledger.results_seq(), "last_error": self.last_error(),
                "hub_url": self.cfg["hub_url"] if self.cfg else "",
                "log": str(self.log_path), "paused": self.paused,
                "chemstation_enabled": self.bridge is not None, "control_enabled": consent,
                "chemstation": self._cs_block(consent)}
```

(e) In `_do`, before the final `else:` branch, add:

```python
        elif action in ("allow-remote-control", "deny-remote-control"):     # tray only
            on = action == "allow-remote-control"
            try:
                config.set_chemstation_key(self.cfg_path, "control_enabled", on)
                self._cfg_sig = self._sig()
                if self.cfg is not None and isinstance(self.cfg.get("chemstation"), dict):
                    self.cfg["chemstation"] = dict(self.cfg["chemstation"], control_enabled=on)
                log.warning("remote control %s at this PC", "allowed" if on else "turned off")
            except (config.ConfigError, OSError) as exc:
                log.error("cannot save chemstation.control_enabled: %s", exc)
```

(f) In `_heartbeat`, add `"chemstation": self._cs_block(),` to the `payload` dict (after `"results_seq": self.ledger.results_seq()`), and insert, right before `hub_sha = r.json.get("agent_package_sha256")`:

```python
        self._handle_cs_answer(r.json)
```

(g) Add these methods to `Agent` (after `_sync_mirror`):

```python
    # ── the ChemStation bridge ────────────────────────────────────────────
    def _consent(self):
        """chemstation.control_enabled, read fresh from agent.json (the tray's
        Allow remote control). Anything unreadable is False."""
        try:
            return bool(config.chemstation(config.read_raw(self.cfg_path))["control_enabled"])
        except (config.ConfigError, OSError):
            return False

    def _cs_cfg(self):
        if self.cfg is None:
            return None
        try:
            cs = config.chemstation(self.cfg)
        except config.ConfigError as exc:
            msg = "%s (the ChemStation bridge is off)" % exc
            if msg != self.cs_error:
                log.error("%s", msg)
            self.cs_error = msg
            return None
        self.cs_error = None
        return cs

    def _sync_bridge(self):
        cs = self._cs_cfg()
        want = bool(cs and cs["enabled"])
        if want and self.bridge is None:
            self._start_bridge(cs)
        elif not want and self.bridge is not None:
            self._stop_bridge()
        elif want and cs != self._bridge_cfg:
            self.bridge.configure(cs)
            self._bridge_cfg = cs

    def _start_bridge(self, cs):
        self.bridge = Bridge(self.ledger, client_fn=lambda: self.client, cs_cfg=cs,
                             consent_fn=self._consent, transport_factory=self.cs_transport_factory,
                             clock=self.clock, hook_log_path=self.root / "cs_events.log",
                             request_heartbeat=self.request_heartbeat)
        self._bridge_cfg = cs
        self.control = ControlPoller(lambda: self.client, self.bridge.submit)
        if self.cs_threads:
            self.bridge.start()
            self._control_stop = threading.Event()
            self.control.start(self._control_stop)
        log.info("ChemStation bridge on (instrument %d)", cs["instrument"])

    def _stop_bridge(self):
        if self.bridge is None:
            return
        if self._control_stop is not None:
            self._control_stop.set()
        if self.cs_threads:
            self.bridge.stop()
        else:
            self.bridge.close()
        self.bridge = None
        self.control = None
        self._control_stop = None
        self._bridge_cfg = None
        log.info("ChemStation bridge off")

    def _cs_block(self, consent=None):
        if self.bridge is not None:
            return self.bridge.snapshot()
        return disabled_block(self._consent() if consent is None else consent)

    def _cs_busy(self):
        return self.bridge is not None and self.bridge.busy()

    def request_heartbeat(self):
        """Heartbeat at the next tick (a wake: learn cs_sequence now). Any thread."""
        self._hb_now.set()

    def _handle_cs_answer(self, j):
        cs_config = j.get("cs_config")
        if isinstance(cs_config, dict) and self.cfg is not None:
            try:
                if config.apply_cs_config(self.cfg_path, cs_config):
                    self.cfg["chemstation"] = config.chemstation(config.read_raw(self.cfg_path))
                    self._cfg_sig = self._sig()
                    log.info("ChemStation settings from the hub: enabled=%s instrument=%s"
                             " service=%s", cs_config.get("enabled"), cs_config.get("instrument"),
                             cs_config.get("dde_service"))
            except (config.ConfigError, OSError) as exc:
                log.warning("ignoring cs_config from the hub: %s", exc)
        seq = j.get("cs_sequence")
        sid = seq.get("id") if isinstance(seq, dict) else None
        if not (isinstance(sid, int) and not isinstance(sid, bool) and sid > 0):
            sid = None
        stuck = cs_config.get("stuck_minutes") if isinstance(cs_config, dict) else None
        self._sync_bridge()
        if self.bridge is not None:
            self.bridge.set_sequence(sid)
            self.bridge.set_stuck_minutes(stuck)
```

(h) Replace the whole `tick` method with:

```python
    def tick(self):
        now = self.clock()
        while True:
            try:
                self._do(self._actions.get_nowait(), "tray")
            except queue.Empty:
                break
        if self.exit_code is not None:
            return self.exit_code
        self._maybe_reload()
        self._sync_bridge()
        if now >= self._next_update and not self._cs_busy():
            self._update(now)
            if self.exit_code is not None:
                return self.exit_code
        self._scan_and_send(now)
        if (now >= self._next_hb or self.state() != self._last_reported_state
                or self._hb_now.is_set()):
            self._hb_now.clear()
            self._heartbeat(now)
        if self.exit_code is None and now >= self._next_update and not self._cs_busy():
            self._update(now)
        return self.exit_code
```

(i) In `run`, change

```python
            if code is not None:
                log.info("agent exiting with code %d", code)
                return code
```

to

```python
            if code is not None:
                log.info("agent exiting with code %d", code)
                self._stop_bridge()
                return code
```

and the method's last line to:

```python
        self._stop_bridge()
        return self.exit_code if self.exit_code is not None else EXIT_QUIT
```

Also add to the module docstring: `When agent.json chemstation.enabled is on, a bridge thread and a control thread run beside the loop (spec §4); the self-update waits while a run is held or in flight.`

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_core.py tests/agent/test_agent_core.py tests/agent/test_agent_internet.py tests/agent/test_agent_e2e.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/core.py tests/agent/test_agent_core.py tests/agent/test_cs_core.py
git commit -m "v9 A: core runs the bridge (heartbeat block, cs_config, cs_sequence, update waits)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A31: The tray, Allow remote control

**Files:**
- Modify: `agent/gc_agent/tray.py`
- Test: `tests/agent/test_cs_tray.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_tray.py`:

```python
from gc_agent import tray

BASE = {"version": "v9.0.0", "state": "idle", "queued": 0, "rejected": 0, "last_sent": None,
        "mirror_seq": 0, "last_error": None, "hub_url": "http://h", "log": "/x/agent.log",
        "paused": False}


def snap(**kw):
    s = dict(BASE)
    s.update(kw)
    return s


def test_no_chemstation_line_while_the_bridge_is_off():
    assert tray.cs_status_line(snap(chemstation_enabled=False)) is None
    assert not any(line.startswith("ChemStation") for line in tray.status_lines(snap()))


def test_chemstation_line():
    s = snap(chemstation_enabled=True, control_enabled=False,
             chemstation={"bridge": "ok", "acq_status": "STANDBY", "run": None})
    assert tray.cs_status_line(s) == "ChemStation: ok, STANDBY, remote control off"
    s["chemstation"] = {"bridge": "ok", "acq_status": "RUN", "run": {"id": 417, "state": "running"}}
    s["control_enabled"] = True
    assert tray.cs_status_line(s) == "ChemStation: ok, RUN, run 417 running, remote control on"
    s["last_error"] = "boom"
    lines = tray.status_lines(s)
    assert lines[-2].startswith("ChemStation:") and lines[-1] == "Error: boom"
    assert len(lines) <= tray.STATUS_LINES == 7


def test_remote_control_toggle():
    assert tray.remote_control_checked(snap(control_enabled=True)) is True
    assert tray.remote_control_action(snap(control_enabled=True)) == "deny-remote-control"
    assert tray.remote_control_action(snap(control_enabled=False)) == "allow-remote-control"
    assert tray.remote_control_action(snap()) == "allow-remote-control"
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_tray.py -q`
Expected: FAIL — `AttributeError: module 'gc_agent.tray' has no attribute 'cs_status_line'`.

- [ ] **Step 3: Implement** — in `agent/gc_agent/tray.py`:

After the `_STATE_COLOUR` dict add `STATUS_LINES = 7`.

Replace the whole `status_lines` function with:

```python
def cs_status_line(snap):
    """One line about the ChemStation bridge, or None while it is off."""
    if not snap.get("chemstation_enabled"):
        return None
    b = snap.get("chemstation") or {}
    parts = ["ChemStation: %s" % (b.get("bridge") or "-")]
    if b.get("acq_status"):
        parts.append(str(b["acq_status"]))
    r = b.get("run")
    if isinstance(r, dict):
        parts.append("run %s %s" % (r.get("id"), r.get("state")))
    parts.append("remote control %s" % ("on" if snap.get("control_enabled") else "off"))
    return ", ".join(parts)


def remote_control_checked(snap):
    return bool(snap.get("control_enabled"))


def remote_control_action(snap):
    """The core action the Allow remote control item sends (tray only)."""
    return "deny-remote-control" if snap.get("control_enabled") else "allow-remote-control"


def status_lines(snap):
    lines = [
        "GC agent %s: %s" % (snap.get("version"), snap.get("state")),
        "Queued: %d" % snap.get("queued", 0),
        "Rejected: %d" % snap.get("rejected", 0),
        "Last sent: %s" % (snap.get("last_sent") or "-"),
        "Mirror seq: %d" % snap.get("mirror_seq", 0),
    ]
    cs_line = cs_status_line(snap)
    if cs_line:
        lines.append(cs_line)
    if snap.get("last_error"):
        err = str(snap["last_error"])
        lines.append("Error: " + (err if len(err) <= 90 else err[:87] + "..."))
    return lines
```

In `run_with_tray`, replace `status_item` with:

```python
    def status_item(i):
        return Item(lambda _item: (status_lines(agent.snapshot()) + [""] * STATUS_LINES)[i],
                    lambda _icon, _item: None, enabled=False,
                    visible=lambda _item: bool((status_lines(agent.snapshot())
                                                + [""] * STATUS_LINES)[i]))
```

add, after `toggle_pause`:

```python
    def toggle_remote_control(_icon, _item):
        agent.request(remote_control_action(agent.snapshot()))
```

and replace the `menu = Menu(…)` call with:

```python
    menu = Menu(
        *[status_item(i) for i in range(STATUS_LINES)],
        Menu.SEPARATOR,
        Item("Open hub", open_hub),
        Item("Open log", open_log),
        Item("Settings…", settings),
        Item(lambda _item: pause_label(agent.snapshot()), toggle_pause),
        Item("Allow remote control", toggle_remote_control,
             checked=lambda _item: remote_control_checked(agent.snapshot()),
             visible=lambda _item: bool(agent.snapshot().get("chemstation_enabled"))),
        Item("Retry rejected", lambda _i, _t: agent.request("retry-rejected")),
        Item("Restart", lambda _i, _t: agent.request("restart")),
        Item("Quit", lambda _i, _t: agent.request("quit")),
    )
```

Update the module docstring's menu sentence to: `Menu: status lines (version, state, queued, rejected, last sent, mirror seq, the ChemStation bridge when on, last error), Open hub, Open log, Settings…, Pause/Resume, Allow remote control (only while the bridge is on; it writes agent.json chemstation.control_enabled through the agent's tray-only actions), Retry rejected, Restart, Quit.`

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_tray.py tests/agent/test_agent_tray.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/gc_agent/tray.py tests/agent/test_cs_tray.py
git commit -m "v9 A: tray Allow remote control and a ChemStation status line" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A32: The agent package ships the bridge and the macro

**Files:**
- Modify: `agent/build_package.py`, `tests/test_release_package.py`
- Test: `tests/agent/test_cs_package.py`

- [ ] **Step 1: Write the failing test** — `tests/agent/test_cs_package.py`:

```python
import importlib.util
import subprocess
import sys
import zipfile
from pathlib import Path

from gc_agent import updater

REPO = Path(__file__).resolve().parents[2]
CS_FILES = ["gc_agent/chemstation/%s.py" % m for m in
            ("__init__", "rules", "transport", "dde", "poller", "probe", "ops", "outbox",
             "runner", "executor", "bridge", "control")]
MACRO = "gc_agent/chemstation/hooks/asap_hooks.mac"


def _builder():
    spec = importlib.util.spec_from_file_location("bp_cs", str(REPO / "agent" / "build_package.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_real_package_ships_the_bridge_and_the_macro(tmp_path):
    out = tmp_path / "agent.zip"
    _builder().build(REPO / "agent", "v9.0.0", out)
    names = set(zipfile.ZipFile(str(out)).namelist())
    for n in CS_FILES + [MACRO]:
        assert n in names, n
    assert zipfile.ZipFile(str(out)).read(MACRO).startswith(b"! ASAP Labs GC agent")


def test_only_py_and_mac_files(tmp_path):
    src = tmp_path / "src"
    hooks = src / "gc_agent" / "chemstation" / "hooks"
    hooks.mkdir(parents=True)
    (src / "gc_agent" / "__init__.py").write_text("", encoding="utf-8")
    (src / "gc_agent" / "chemstation" / "__init__.py").write_text("", encoding="utf-8")
    (hooks / "x.mac").write_text("! m\n", encoding="ascii")
    (hooks / "notes.txt").write_text("no", encoding="ascii")
    (src / "agent_main.py").write_text("", encoding="utf-8")
    (src / "requirements-agent.txt").write_text("", encoding="utf-8")
    out = tmp_path / "a.zip"
    _builder().build(src, "v1.0.0", out)
    assert sorted(zipfile.ZipFile(str(out)).namelist()) == [
        "VERSION", "agent_main.py", "gc_agent/__init__.py", "gc_agent/chemstation/__init__.py",
        "gc_agent/chemstation/hooks/x.mac", "requirements-agent.txt"]


def test_the_update_smoke_test_imports_the_bridge(tmp_path):
    out = tmp_path / "agent.zip"
    _builder().build(REPO / "agent", "v9.0.0", out)
    dest = tmp_path / "v9"
    updater.safe_extract(out.read_bytes(), dest)
    r = subprocess.run([sys.executable, "-c", updater.SMOKE_IMPORTS
                        + "; import gc_agent.chemstation.bridge, gc_agent.chemstation.probe"],
                       cwd=str(dest), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
```

In `tests/test_release_package.py`, in `test_required_files_present`, replace

```python
                     "agent/gc_agent/core.py", "agent/requirements-agent.txt",
```

with

```python
                     "agent/gc_agent/core.py", "agent/requirements-agent.txt",
                     "agent/gc_agent/chemstation/bridge.py",
                     "agent/gc_agent/chemstation/hooks/asap_hooks.mac",
```

- [ ] **Step 2: Run it and see it fail**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_package.py -q`
Expected: FAIL — `gc_agent/chemstation/hooks/asap_hooks.mac` missing from the zip.

- [ ] **Step 3: Implement** — in `agent/build_package.py`:

After `_ROOT_FILES = (…)` add:

```python
_DATA_SUFFIXES = (".mac",)     # the ChemStation hook macro (spec §4)
```

Replace in `_entries` the loop

```python
    for p in sorted(pkg.rglob("*.py")):
        rel = p.relative_to(agent_dir)
        if "__pycache__" in rel.parts:
            continue
        yield rel.as_posix(), p.read_bytes()
```

with

```python
    for p in sorted(pkg.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(agent_dir)
        if "__pycache__" in rel.parts:
            continue
        if p.suffix == ".py" or p.suffix.lower() in _DATA_SUFFIXES:
            yield rel.as_posix(), p.read_bytes()
```

and in the module docstring change "the ``gc_agent/`` package (``*.py`` only)" to "the ``gc_agent/`` package (``*.py``, plus ``*.mac``: the ChemStation hook macro)".

- [ ] **Step 4: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_package.py tests/agent/test_agent_updater.py tests/agent/test_agent_e2e.py -q`
Run: `python -m pytest -p no:cacheprovider tests/test_release_package.py -q -k "required_files_present or every_runtime_module_ships"`
Expected: PASS (both).

- [ ] **Step 5: Commit**

```bash
git add agent/build_package.py tests/agent/test_cs_package.py tests/test_release_package.py
git commit -m "v9 A: the agent package ships the chemstation bridge and the hook macro" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A33: Compatibility with a v8.3.0 hub, and a rollback mid-sequence

**Files:**
- Modify: `tests/agent/cs_kit.py`
- Test: `tests/agent/test_cs_compat.py`

- [ ] **Step 1: Write the test** — append to `tests/agent/cs_kit.py`:

```python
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
```

`tests/agent/test_cs_compat.py`:

```python
"""Master §8 items 7 and 8: the v9 agent against a v8.3.0 hub (no cs fields
in the heartbeat answer, 401 on the new routes) keeps working and never
starts a vial; a hub rolled back mid-sequence stops the GC after the
current run."""
import os
import time

from cs_kit import agent_root, cycle, go, make_agent, run, run_commands

ON = {"enabled": True, "dde_service": "HPCORE", "control_enabled": True}


def test_a_default_v9_agent_against_a_v8_hub(tmp_path, hub, clock, cs):
    hub.legacy_v8 = True
    root = agent_root(tmp_path, hub)
    (root / "watch" / "a.CDF").write_bytes(b"CDF-1")
    os.utime(str(root / "watch" / "a.CDF"), (1000, 1000))
    a = make_agent(root, clock, cs)
    cycle(a, clock, 10, dt=31)
    assert a.ledger.counts()["sent"] == 1 and a.state() == "idle"
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"
    assert not [r for r in hub.requests if "/chemstation/" in r.path]
    assert cs.requests == [] and cs.executed == []


def test_the_bridge_on_against_a_v8_hub_starts_nothing(tmp_path, hub, clock, cs, phase0_done):
    hub.legacy_v8 = True
    a = make_agent(agent_root(tmp_path, hub, ON), clock, cs)
    cycle(a, clock, 12)
    cs.start_external_run("MANUAL01", "walk-in")
    cycle(a, clock, 120)
    assert a.bridge is not None and a.bridge.snapshot()["bridge"] == "ok"
    assert hub.cs_next_calls == [] and cs.executed == []
    assert a.bridge.outbox.pending() >= 2                 # events kept for a v9 hub, not dropped
    assert a.state() == "idle"


def test_a_hub_rolled_back_mid_sequence_stops_after_the_current_run(tmp_path, hub, clock, cs,
                                                                    phase0_done):
    hub.cs_sequence = {"id": 5}
    expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock() + 3600))
    hub.cs_next_script = [(200, go(lease=[run(418, vial=14), run(419, vial=2, kind="qc")],
                                   expires=expires))]
    a = make_agent(agent_root(tmp_path, hub, ON), clock, cs)
    cycle(a, clock, 20)
    assert a.bridge.runner.run_block() == {"id": 417, "state": "running"}
    hub.legacy_v8 = True                                  # rolled back to v8.3.0
    cycle(a, clock, 720)                                  # an hour
    assert run_commands(cs) == ["GC2_R000417"]
    assert a.bridge.runner.lease == [] and a.bridge.runner.busy() is False
```

- [ ] **Step 2: Run it** — this task pins behaviour already built, so it is expected to pass at once. To see it fail, temporarily add `self.void_lease = lambda why: None` as the last line of `Runner.__init__` and run:

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_compat.py -q`
Expected with the planted line: FAIL in `test_a_hub_rolled_back_mid_sequence_stops_after_the_current_run` (the lease is not emptied). Remove the line.

- [ ] **Step 3: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_compat.py tests/agent/test_agent_compat.py -q`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add tests/agent/cs_kit.py tests/agent/test_cs_compat.py
git commit -m "v9 A: compat test (v9 agent vs a v8.3.0 hub, rollback mid-sequence)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A34: The agent end to end, in process

**Files:**
- Test: `tests/agent/test_cs_agent_e2e.py`

- [ ] **Step 1: Write the test** — `tests/agent/test_cs_agent_e2e.py`:

```python
"""The whole agent against the fake hub and the fake ChemStation: the hub
turns the bridge on (cs_config), names a sequence, says go; the vial runs;
the reports and events arrive in order; the CDF carries X-GC-Run; the
heartbeat block follows the run."""
import os

from cs_kit import agent_root, cycle, go, make_agent, run_commands


def test_one_vial_end_to_end(tmp_path, hub, clock, cs, phase0_done):
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE"}
    hub.cs_sequence = {"id": 5}
    hub.cs_next_script = [(200, go())]
    root = agent_root(tmp_path, hub, {"control_enabled": True})
    a = make_agent(root, clock, cs)
    cycle(a, clock, 1)
    assert a.bridge is not None
    cycle(a, clock, 30)
    assert {"id": 417, "state": "running"} in [h["chemstation"]["run"] for h in hub.heartbeats]
    for _ in range(400):
        if not a.bridge.busy():
            break
        cycle(a, clock, 1)
    cycle(a, clock, 3)
    assert [(rid, b["state"]) for rid, b in hub.cs_run_reports] == \
        [(417, "started"), (417, "running"), (417, "ended")]
    assert hub.cs_next_calls[0][0] == 5 and hub.cs_next_calls[0][1]["restarted"] is True
    assert len(hub.cs_next_calls) >= 2                     # asked again after the vial
    assert run_commands(cs) == ["GC2_R000417"]
    assert "state" in {e["kind"] for e in hub.cs_events}
    assert [e["seq"] for e in hub.cs_events] == list(range(1, len(hub.cs_events) + 1))
    cdf = root / "watch" / "GC2_R000417.CDF"
    cdf.write_bytes(b"CDF run 417")
    os.utime(str(cdf), (1000, 1000))
    cycle(a, clock, 2)
    ingest = hub.by_path("/api/ingest")
    assert ingest and ingest[-1].header("X-GC-Run") == "417"
    cycle(a, clock, 7)                                     # the next heartbeat (30 s)
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "ok"
    assert hub.heartbeats[-1]["chemstation"]["run"] is None
```

- [ ] **Step 2: Run it** — it pins behaviour already built and is expected to pass at once. To see it fail, temporarily delete the line `self.sender.run_for = RunStore(self.ledger, clock=clock).run_for_cdf` from `Agent.__init__`:

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_agent_e2e.py -q`
Expected with the line deleted: FAIL (`X-GC-Run` is None). Put the line back.

- [ ] **Step 3: Run it and see it pass**

Run: `python -m pytest -p no:cacheprovider tests/agent/test_cs_agent_e2e.py -q`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add tests/agent/test_cs_agent_e2e.py
git commit -m "v9 A: in-process end-to-end test of one vial" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task A35 (OPTIONAL, later, not blocking the lane): a real DDEML server on the Windows CI leg

Spec §19 asks for "a Windows CI leg [that] runs a real DDEML server with the same behaviour against `dde.py`". Lane A is done without it; do it after the lane merges, as its own small PR. It runs only on Windows and only when `GC_AGENT_DDE_SERVER=1` (so a flaky DDE broadcast on a CI runner can never block a release).

**Files:**
- Create: `tests/agent/dde_server_win.py`, `tests/agent/test_cs_dde_server.py`
- Modify: `.github/workflows/agent-ci.yml`

- [ ] **Step 1: Write the server** — `tests/agent/dde_server_win.py`:

```python
"""A DDEML server (Windows only) backed by a FakeChemStation, on its own
thread with its own message loop, for testing dde.DdeTransport for real."""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

CP_WINUNICODE = 1200
CF_TEXT = 1
APPCLASS_STANDARD = 0
CBF_SKIP_ALLNOTIFICATIONS = 0x003C0000
DNS_REGISTER = 1
DNS_UNREGISTER = 2
XTYP_CONNECT = 0x1062
XTYP_REQUEST = 0x20B0
XTYP_EXECUTE = 0x4050
DDE_FACK = 0x8000
DDE_FNOTPROCESSED = 0
WM_QUIT = 0x0012
TOPICS = ("SYSTEM", "CPWAIT", "CPNOWAIT")


class DdeServer(threading.Thread):
    def __init__(self, service, fake):
        super().__init__(daemon=True)
        self.service = service
        self.fake = fake
        self.ready = threading.Event()
        self.errors = []
        self._tid = None

    def run(self):
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        HSZ = HCONV = HDDEDATA = ctypes.c_void_p
        CB = ctypes.WINFUNCTYPE(HDDEDATA, wintypes.UINT, wintypes.UINT, HCONV, HSZ, HSZ,
                                HDDEDATA, ctypes.c_size_t, ctypes.c_size_t)
        u.DdeInitializeW.argtypes = [ctypes.POINTER(wintypes.DWORD), CB, wintypes.DWORD,
                                     wintypes.DWORD]
        u.DdeCreateStringHandleW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int]
        u.DdeCreateStringHandleW.restype = HSZ
        u.DdeNameService.argtypes = [wintypes.DWORD, HSZ, HSZ, wintypes.UINT]
        u.DdeNameService.restype = HDDEDATA
        u.DdeQueryStringW.argtypes = [wintypes.DWORD, HSZ, wintypes.LPWSTR, wintypes.DWORD,
                                      ctypes.c_int]
        u.DdeGetData.argtypes = [HDDEDATA, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        u.DdeCreateDataHandle.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                          wintypes.DWORD, HSZ, wintypes.UINT, wintypes.UINT]
        u.DdeCreateDataHandle.restype = HDDEDATA
        u.DdeUninitialize.argtypes = [wintypes.DWORD]
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                  wintypes.UINT]
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        inst = wintypes.DWORD(0)

        def text(hsz):
            buf = ctypes.create_unicode_buffer(256)
            u.DdeQueryStringW(inst.value, hsz, buf, 256, CP_WINUNICODE)
            return buf.value

        def callback(utype, _fmt, _hconv, hsz1, hsz2, hdata, _d1, _d2):
            try:
                if utype == XTYP_CONNECT:
                    return 1 if text(hsz1) in TOPICS else 0
                if utype == XTYP_REQUEST:
                    value = self.fake.request(text(hsz1), text(hsz2)).encode("cp1252") + b"\0"
                    buf = ctypes.create_string_buffer(value, len(value))
                    return u.DdeCreateDataHandle(inst.value, buf, len(value), 0, hsz2, CF_TEXT, 0)
                if utype == XTYP_EXECUTE:
                    n = u.DdeGetData(hdata, None, 0, 0)
                    buf = ctypes.create_string_buffer(n)
                    u.DdeGetData(hdata, buf, n, 0)
                    cmd = buf.raw.split(b"\0", 1)[0].decode("cp1252")
                    topic = text(hsz1)
                    self.fake.execute(topic, cmd, topic == "CPWAIT", 60 if topic == "CPWAIT" else 10)
                    return DDE_FACK
            except Exception as exc:              # recorded for the test, never raised into DDEML
                self.errors.append(exc)
                return DDE_FNOTPROCESSED
            return 0

        self._cb = CB(callback)
        u.DdeInitializeW(ctypes.byref(inst), self._cb,
                         APPCLASS_STANDARD | CBF_SKIP_ALLNOTIFICATIONS, 0)
        hsz = u.DdeCreateStringHandleW(inst.value, self.service, CP_WINUNICODE)
        u.DdeNameService(inst.value, hsz, None, DNS_REGISTER)
        self._tid = k.GetCurrentThreadId()
        self.ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        u.DdeNameService(inst.value, hsz, None, DNS_UNREGISTER)
        u.DdeUninitialize(inst.value)

    def stop(self):
        ctypes.WinDLL("user32").PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        self.join(10)
```

`tests/agent/test_cs_dde_server.py`:

```python
import io
import os
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32" or os.environ.get(
    "GC_AGENT_DDE_SERVER") != "1", reason="real DDEML server: Windows CI with GC_AGENT_DDE_SERVER=1")


def test_dde_transport_against_a_real_server():
    from dde_server_win import DdeServer
    from fakes.fake_chemstation import FakeChemStation
    from gc_agent.chemstation import probe
    from gc_agent.chemstation.dde import DdeTransport
    fake = FakeChemStation(time.time)
    server = DdeServer("GCHUBTEST%d" % os.getpid(), fake)
    server.start()
    assert server.ready.wait(10)
    try:
        t = DdeTransport(server.service)
        try:
            assert t.request("SYSTEM", "Status") == "READY"
            assert t.request("CPNOWAIT", "ACQSTATUS$") == "STANDBY"
            t.execute("CPNOWAIT", '_SAMPLE$ = "40329"', False, 5)
            assert fake.sample == "40329"
        finally:
            t.close()
        out = io.StringIO()
        assert probe.main(["--service", server.service], out=out) == 0
        assert fake.executed == [("CPNOWAIT", '_SAMPLE$ = "40329"', False, 5)]
    finally:
        server.stop()
    assert server.errors == []
```

- [ ] **Step 2: Run it** on a Windows machine: `set GC_AGENT_DDE_SERVER=1` then `python -m pytest -p no:cacheprovider tests/agent/test_cs_dde_server.py -q -rs`. Expected: PASS (on macOS/Linux: 1 skipped).

- [ ] **Step 3: Wire it into CI** — in `.github/workflows/agent-ci.yml`, give the "Agent tests" step `env: GC_AGENT_DDE_SERVER: ${{ runner.os == 'Windows' && '1' || '0' }}`.

- [ ] **Step 4: Commit**

```bash
git add tests/agent/dde_server_win.py tests/agent/test_cs_dde_server.py .github/workflows/agent-ci.yml
git commit -m "v9 A: real DDEML server test on the Windows CI leg (optional)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Lane A done when

Run from the lane's worktree with `set -o pipefail`; each must exit 0.

1. `python -m pytest -p no:cacheprovider tests/agent -q -rs` passes (pytest, pystray and Pillow installed). The only skips allowed are the platform skips in `test_cs_dde.py` (and Task A35's test when it exists); `test_cs_rules.py::test_shared_case_file_every_case` must **not** be skipped once lane P has merged (re-run after merging P).
2. `python -m pytest -p no:cacheprovider tests/agent/test_cs_ops_ast.py tests/agent/test_agent_compat.py -q` passes (the allowlist proof; Python 3.9 syntax and stdlib-only imports for every `agent/**/*.py`).
3. `python -m pytest -p no:cacheprovider tests/test_release_package.py -q` passes.
4. `out="$(mktemp -d)/gc-agent.zip" && python agent/build_package.py --version v9.0.0-dev --out "$out" && python -c "import sys, zipfile; n = set(zipfile.ZipFile(sys.argv[1]).namelist()); assert 'gc_agent/chemstation/hooks/asap_hooks.mac' in n and 'gc_agent/chemstation/bridge.py' in n" "$out"` exits 0.
5. `grep -n "^VIAL_VARIABLE = None$" agent/gc_agent/chemstation/ops.py && grep -n "^ABORT_COMMAND = None$" agent/gc_agent/chemstation/ops.py` both print a line (phase 0 ships switched off, master §9).
6. The branch's push is green on `.github/workflows/agent-ci.yml` (Ubuntu and Windows, Python 3.9 and 3.14): `gh run list --workflow agent-ci.yml --branch <lane branch> --limit 1` shows `completed success`.

## Critic brief

You review lane A blind: you get the diff (`git diff feat/chemstation-bridge...<lane branch> -- agent tests/agent tests/fakes tests/test_release_package.py`), the master plan's §0, §3.1, §5, §8 and §9, and spec §4, §5, D17, §15, §17, §18, §19. You do not get the builder's summary. Answer each with evidence (a test name or a code line), and write a failing test for anything you find before it is fixed:

1. **Fail closed.** Can anything start a vial without an HTTP 200 `go` whose run passes `check_run`, other than `Runner._lease_due` under its exact D17 conditions? Walk `runner.py`, `executor.py`, `bridge.py`. Does a lost `/next` answer, a 5xx, a timeout, a 401/404, a malformed body or a `go` with an extra field start anything?
2. **Allowlist.** Is `ops._send` the only caller of `Transport.execute`, and does every command string come from a `_cmd_*` builder that validated its one argument? Does `tests/agent/test_cs_ops_ast.py` really prove it (try to plant a bypass it misses)?
3. **Consent and phase 0.** With `chemstation.control_enabled` false or `VIAL_VARIABLE`/`ABORT_COMMAND` None, is nothing sent (the fake's `executed` stays empty)? Can the hub turn on `control_enabled` (via `cs_config` or a heartbeat `command`)?
4. **The lease (D17).** Can any path start a run after the lease's `qc` run, start a lease run after any hub answer (2xx, 4xx on `/next` or on an outbox report, a LAN answer), after a restart, consent off, a run problem, a failed/refused/unknown run, or expiry? Is "unreachable" exactly network error/timeout/5xx/Cloudflare block on both addresses? Are offline reports marked and delivered in order before the next `/next`?
5. **Outbox.** Is every report durable before it is sent; is the order kept across kinds; is nothing dropped on 5xx/timeouts/network errors; is a 409 dropped; can an event flood crowd out a run report?
6. **Interlocks.** Wait vs refuse exactly as spec §4 (NOTREADY / PRERUN with `_MethodOn` 0 wait; BUSY > 60 s, `_SequenceOn`/`_MethodOn` 1, `_InstName$` mismatch (trimmed, casefolded), consent off refuse)? Can a held `go` start after `stuck_minutes`?
7. **Threads.** Is the DDE transport only ever touched by the bridge thread (the executor runs inside `Bridge.step`)? Are `snapshot()`, `busy()`, `submit()`, `set_sequence()` safe from other threads? Does Quit/Restart stop both threads; does the self-update wait for a held or in-flight run?
8. **Windows and 3.9.** Is ctypes only touched inside `dde._load_api`? Do the DDEML signatures (argtypes/restypes, XTYP values, CF_TEXT, `DdeGetData` sizing, `DdeFreeDataHandle`, conversation cleanup) look right? Any 3.9-incompatible syntax in `agent/` or `tests/fakes/`?
9. **Seams to report to the integration critic:** contract notes 3 (`stuck_minutes`), 4 (disabled block vs run-setup item 1), 9 (a lost `go` answer), 10 (`X-GC-Run-Folder`), 11 (`instrument_name`), 27 (what voids the lease), 28 (`offline` only for lease runs).
10. **Tests that cannot fail.** Point out any test that passes whatever the code does (e.g. asserting on the fake rather than the agent), and any spec §19 runner case with no test.
