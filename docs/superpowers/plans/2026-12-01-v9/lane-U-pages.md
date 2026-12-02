# Lane U: Pages — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and contracts first. Needs lanes H and J merged.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax. Work in your own worktree off `feat/chemstation-bridge` after lanes H and J are merged into it. TDD: every "Expected: FAIL" step is run. Run the Selenium files on their own (`-p no:cacheprovider`), never in a worktree another agent is testing in.

**Goal:** the pages of v9.0.0 (spec §13, §14, §16; the approved mockups `rack-layout.html` layout C, `builder-v2.html`, `recovery-v3.html`, `run-setup-v2.html`): a GC's **run page** (tray over a timeline, the run list beside, the gate in a sentence, the QC-only banner and "Get GC-2 back to green" card, the samples before a failed QC, the lease banner of D17), the **sequence builder** (a sheet over the run page), the **run setup page**, **Settings → Alerts**, the instrument page's **Run** and **Run setup · 6 of 10** links, the instrument cards' run line, and the Calibration page's `&sample=<id>`. Every page extends `_layout.html` (tokens, both themes, the version badge, the shell, the mobile rules), builds agent and server strings with `textContent` only, asks for the admin password through the page's one `GCAdminUnlock`, and has a way out of every state it shows.

**Pure logic** is lane J's (`GCSequenceLogic`, `GCRunView`, `GCRunSetupLogic`); this lane is DOM glue, CSS, one read route, a test fixture and the Selenium smoke.

## Contract notes

1. **What the pages read is lane H's "Answers lane H serves" list** (`lane-H-hub.md`, the end of its contract notes), through lane J's four adapters only. Task U1's seam test (`tests/test_run_views_shape.py`) boots a hub with this lane's fixture and asserts every field the adapters read, so a name lane H changed while building fails there first; the fix goes into the adapter (`static/js/run_view.js` / `run_setup_logic.js`) and its node test, never into page code. The adapters already tolerate the QC view's two spellings (`failed`/`trigger`, `samples_before_fail`/`samples_before`, a batch object or list) because lane H's QC view task was not written when this plan was.
2. **No GET lists a GC's methods or the result columns.** Lane H keeps `cs_inventory` and `cs_settings.RESULT_COLUMNS` server-side (the checks use them), but the builder's method select, run setup item 4's default method and item 5's column choice need them. Task U1 adds one read route to `sequences_api.py`: `GET /api/instruments/<iid>/chemstation/methods` (session) → `{"instrument_id", "methods": [sorted names], "result_columns": [...]}`, 404 for an unknown id, with its row in the T4 route-fate table.
3. **Bodies this lane sends** (lane H's code): draft save `{"runs": [{"name", "kind", "vial"}], "method"}` with `vial` only for a typed (pinned) vial; `POST /api/sequences/check` `{"instrument_id", "runs", "method"}` (the route has no id in its path; U1 pins it); run edits `{"insert": {"rows", "after": run id | null, "front": bool}}` (lane H's `_insert`, not master §4's `at_position`), `{"remove": [ids]}`, `{"move": [every waiting id, new order]}`; resolve `{"action"}`; pause/resume `{}`; cancel and abort `{"confirm": <typed GC name>}`; settings `{"settings": {...}}` or `{"control_enabled": bool}`; tick `{"item", "done"}`; trial `{"confirm"}` to open, `{"end": true}` to end; QC only `{"reason"}`, `{"resume"}`, `{"blank_first"}`, `{"count"}`, `{"sample_ids": null | [ids]}`; alerts `{"server"?, "topic"?: "generate" | name | "", "token"?: null keeps | "" clears | text, "events"?}`.
4. **A refused change** (409 `{error, reason}`) is shown in the place the person acted (the builder's problem list, a row, the card's line) with `GCRunView.refusalText` (D17's `leased` in words), never only in a toast that disappears.
5. **Live.** `/api/live`'s new `chemstation` summary is dropped by `live.js` today (it copies only the fields it knows). Task U8 makes `applyResponse` keep it in the poller's state and adds `GCLive.chemstation()`, without changing the `update` object (so every existing live test still holds); a change of it counts as a change. The run and run setup pages refetch their own routes (background GETs) when an update's `instruments` names their GC (lane H publishes `instrument` on a heartbeat block, an event or a decision, and its `sequence`/`qc` events add the id too: its contract note 19), when `kinds` names `sequence` or `qc`, or on a reset; plus a 60 s safety net and a 15 s re-render for "N min left" and countdowns.
6. **Pages** get `instrument_id`, `instrument_name`, `page`, `nav`, `app_version` from lane H's page routes; the templates print `instrument_name` so the first paint already names the GC.
7. **Alerts never leave a test machine.** There is no URL override for ntfy (lane H accepts https servers that are not this machine), so no test presses **Send test**, and the alerts smoke boots a hub with no active sequence (nothing is enqueued). The run-page smoke hub has active sequences whose GC PCs are silent (lane H enqueues "agent offline" rows) but no topic, so lane H's Sender marks them failed without a network call.
8. **The QR code** comes from `qrcode-generator@1.4.4` on jsDelivr (like Plotly on cdn.plot.ly), drawn with `createElementNS` (one `<path>`), never `innerHTML`. Without it (offline) the subscribe link shows alone with "QR code unavailable (no internet on this computer)".
9. **D17 (the lease).** Lane H confirms `lease` is non-null only while the GC PC is silent and the lease is unexpired. When the sequence view has `lease`, the run page shows the lease banner (`GCRunView.leaseText`), marks those runs "may run on its own" and disables their Remove and Move with the reason; a run that ran offline shows "ran while the hub was unreachable" in its row and its timeline block's title. A pause stays allowed (spec: it takes effect at the GC's next answer).
10. **The Calibration page opens a CAL run** by making it the GC's calibration run (`POST /api/admin/instruments/<iid>/calibration-cdf {sample_id}`, the existing route: a new CDF clears the old peak assignments, the same file keeps them). With `&sample=<id>` the page names the run and offers **Use this run** unless the QC view says it already is the GC's calibration run.

11. **ChemStation's own name for the GC (coordinator's patch).** `cs_settings.cs_inst_name` is what the hub sends as a go's `instrument_name` (the display name when unset); the agent refuses vials when it differs from ChemStation's `_InstName$`. When run setup item 2 carries `action: "use-cs-name"`, the run setup page shows "Use '<the block's inst_name>'", which posts `{settings: {cs_inst_name: <that name>}}` to `/api/admin/instruments/<iid>/chemstation/settings` (the password is added by `GCShell.adminPost`); item 4's form gains "ChemStation's name for this GC" (empty = the display name). Wording: lane J's `csNameView`, `CS_NAME_LABEL`.
12. **The sidebar's run-setup count (spec §14's last bullet) is dropped from v9.0.0** (coordinator). The count shows on the instrument page, the run page's top bar and the run setup page.

## Files

- Create: `templates/run.html`, `templates/run_setup.html`, `templates/_confirm_dialog.html`
- Create: `static/js/run_page.js`, `static/js/sequence_builder.js`, `static/js/run_setup_page.js`, `static/js/alerts_settings.js`, `static/js/confirm_dialog.js`
- Create: `static/css/run.css`
- Create (tests): `tests/run_ui_demo.py` (fixture builder), `tests/test_run_views_shape.py`, `tests/test_ui_run_smoke.py`, `tests/js/alerts_settings.test.js`
- Modify: `sequences_api.py` (the methods route), `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md` (its fate row)
- Modify: `templates/settings.html` + `static/js/settings_logic.js` (Alerts section), `templates/instrument_detail.html` + `static/js/instrument_detail.js` (Run, Run setup · N of 10), `static/js/instruments_home.js` + `templates/instruments_home.html` (run line), `static/js/live.js` (`chemstation`), `templates/calibration.html` + `static/js/calibration.js` + `static/css/calibration.css` (`&sample=`), `static/css/gc_pages.css` (the card's run line)
- Modify (tests): `tests/js/run.js`, `tests/js/settings_logic.test.js`, `tests/js/live.test.js`, `tests/js/calibration.test.js`, `tests/test_ui_contrast.py` (`run.css`, new pairs), `tests/test_ui_v31_static.py` (new scripts and templates)

---

### Task U1: The run fixture, the view-shape seam test and the methods route

**Files:** Create `tests/run_ui_demo.py`, `tests/test_run_views_shape.py`; Modify `sequences_api.py`, `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md`.

- [ ] **Step 1: Write the fixture builder.** Create `tests/run_ui_demo.py` (test plumbing, written through lane S's `cs_store` before the hub boots; no `test_` prefix):

```python
"""A hub data folder for the v9 run pages (lane U's Selenium smoke and the
view-shape seam test): ``ui_setup_demo.build`` (GC-1 checked in, GC-2 set
up) plus ChemStation facts and three run states, written through
``cs_store`` (master plan §4) before the hub boots.

* ``gc1`` (GC-1): idle. Bridge on, a fresh ``chemstation`` block (STANDBY,
  SIMDISB.M), two methods in its inventory, no sequence and no draft.
* ``gc2`` (GC-2): a running sequence of 40 runs: Blank and AF26 first (AF26
  passed), runs 3-8 ended, run 9 injecting (started 12 minutes ago), runs
  10-40 waiting, AF26 again at runs 12, 24 and 40.
* ``gc3`` (GC-3): QC only after AF26 failed its 90% cut at run 12: runs 3-11
  ran before it, two CAL runs, a batch of three AF26 runs (two passed, the
  third injecting), customer samples waiting. ChemStation calls it "GC 3"
  (``_InstName$``), not "GC-3", so run setup item 2 offers "Use 'GC 3'".

Nothing here sets an ntfy topic (lane U contract note 7). Not a test module;
needs numpy, netCDF4, scipy (like hub_boot).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cs_settings
import cs_store
import instruments
import store
import ui_setup_demo
from hub_boot import LIVE_SINCE, SIMDIS

RYAN = ui_setup_demo.RYAN
QC = "AF26"
CAL = "D2887 Cal Std"
CYCLE = timedelta(minutes=18)
TESTS = (("IBP", "2887 IBP", 154.8, 148.15, 161.87), ("10% Recovery", "2887 T10", 187.4, 185.05, 190.21),
         ("50% Recovery", "2887 T50", 250.9, 249.29, 253.45), ("90% Recovery", "2887 T90", 334.8, 331.48, 338.32),
         ("FBP", "2887 FBP", 362.0, 358.96, 368.20))


@dataclass
class Demo:
    hub: object
    db: Path
    now: datetime
    seq: dict = field(default_factory=dict)       # iid -> sequence id
    runs: dict = field(default_factory=dict)      # iid -> [run ids by position]
    samples: dict = field(default_factory=dict)   # name -> sample id


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _local(dt: datetime) -> str:
    """Naive hub-local, the samples' own form (``YYYY-MM-DD HH:MM:SS``)."""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _settings(db, iid: str) -> None:
    cs_store.cs_instrument.set_settings(iid, cs_settings.clean(
        {"bridge_enabled": True, "default_method": SIMDIS, "cal_name": CAL}), db=db)


def _block(name: str, acq: str, now: datetime, **over) -> dict:
    b = {"bridge": "ok", "service": name.replace("-", ""), "cp_status": "READY", "acq_status": acq,
         "acq_status_since": _local(now - timedelta(minutes=12)), "method_on": 1 if acq == "RUN" else 0,
         "sequence_on": 0, "method": SIMDIS, "data_file": None, "sample": None, "inst_name": name,
         "control_enabled": False, "run": None, "abort_supported": False, "vial_supported": False,
         "polled_at": _local(now)}
    b.update(over)
    return b


def _row(name: str, kind: str, vial: int, **kw) -> dict:
    return {"name": name, "kind": kind, "vial": vial, "vial_pinned": 0, "method": None,
            "batch_id": kw.get("batch_id"), "added_in_qc_only": kw.get("added_in_qc_only", 0), "note": None}


def _sample(demo: Demo, iid: str, lab_id: str, inj: datetime, key: str) -> int:
    results = store.get_revision(demo.hub.ids["final"], db=demo.db)["results"]
    sid = store.samples.insert_received(iid, lab_id, _local(inj), "csv", cdf_sha256=None, cdf_path=None,
                                        method_name=SIMDIS, status="final", db=demo.db)
    with store.connection(demo.db) as conn:
        with store.write_txn(conn):
            store.add_revision(conn, sid, results, reason="import", by="test")
    demo.samples[key] = sid
    return sid


def _cuts(t90: float) -> list:
    out = []
    for test, column, value, low, high in TESTS:
        v = t90 if test == "90% Recovery" else value
        out.append({"test": test, "column": column, "raw": v, "value": v, "low": low, "high": high,
                    "expected": round((low + high) / 2, 2), "correction": 0.0, "form": "corrected",
                    "ok": low <= v <= high})
    return out


def _verdict(demo: Demo, iid: str, run_id: int, at: datetime, t90: float, key: str) -> None:
    sid = _sample(demo, iid, QC, at, key)
    cs_store.runs.update(run_id, sample_id=sid, db=demo.db)
    ok = 331.48 <= t90 <= 338.32
    cs_store.verdicts.add(sample_id=sid, revision=1, instrument_id=iid, run_id=run_id, qc_name=QC,
                          injection_dt=_local(at), at=_utc(at + timedelta(minutes=19)),
                          outcome="pass" if ok else "fail",
                          reason=None if ok else f"90% Recovery read {t90:.1f}, limits 331.5-338.3",
                          cuts=_cuts(t90), limits={"source": "lem", "fetched_at": _utc(at)}, first=True,
                          db=demo.db)


def _sequence(demo: Demo, iid: str, rows: list, started: datetime) -> list:
    seq = cs_store.sequences.create(iid, state="draft", by=RYAN, method=SIMDIS,
                                    at=started - timedelta(minutes=5), db=demo.db)
    ids = cs_store.runs.replace_all(seq, rows, db=demo.db)
    cs_store.sequences.update(seq, state="running", started_at=_utc(started), first_ask_at=_utc(started),
                              db=demo.db)
    demo.seq[iid], demo.runs[iid] = seq, ids
    return ids


def _ran(demo: Demo, iid: str, run_id: int, start: datetime, *, running: bool = False) -> None:
    code = iid.upper()
    fields = {"state": "running" if running else "ended", "attempt": 1, "data_file": f"{code}_R{run_id:06d}",
              "started_at": _utc(start)}
    if not running:
        fields["ended_at"] = _utc(start + CYCLE - timedelta(minutes=1))
    cs_store.runs.update(run_id, db=demo.db, **fields)


def _gc2(demo: Demo) -> None:
    now = demo.now
    rows, vial = [], 3
    for pos in range(1, 41):
        if pos == 1:
            rows.append(_row("Blank", "blank", 1))
        elif pos in (2, 12, 24, 40):
            rows.append(_row(QC, "qc", 2))
        else:
            rows.append(_row(f"26-{1181 + vial - 1}", "sample", vial))
            vial += 1
    ids = _sequence(demo, "gc2", rows, now - 12 * timedelta(minutes=1) - 8 * CYCLE)
    for k in range(8):                                    # runs 1-8 ended
        _ran(demo, "gc2", ids[k], now - timedelta(minutes=12) - (8 - k) * CYCLE)
    _ran(demo, "gc2", ids[8], now - timedelta(minutes=12), running=True)
    _verdict(demo, "gc2", ids[1], now - timedelta(minutes=12) - 7 * CYCLE, 334.8, "gc2-qc1")
    cs_store.agent_cs.record("gc2", _block("GC-2", "RUN", now, run={"id": ids[8], "state": "running"},
                                           sample=rows[8]["name"], data_file=f"GC2_R{ids[8]:06d}"),
                             _utc(now), db=demo.db)


def _gc3(demo: Demo) -> None:
    now = demo.now
    rows = [_row("Blank", "blank", 1), _row(QC, "qc", 2)]
    rows += [_row(f"26-{1183 + i}", "sample", 3 + i) for i in range(9)]           # runs 3-11
    rows.append(_row(QC, "qc", 2))                                                 # run 12: failed
    rows += [_row(CAL, "cal", 100, added_in_qc_only=1), _row(CAL, "cal", 100, added_in_qc_only=1)]
    rows += [_row(QC, "qc", 2, batch_id="b1", added_in_qc_only=1) for _ in range(3)]  # runs 15-17
    rows += [_row(f"26-{1192 + i}", "sample", 12 + i) for i in range(23)]           # runs 18-40
    t0 = now - 16 * CYCLE - timedelta(minutes=9)
    ids = _sequence(demo, "gc3", rows, t0)
    for k in range(16):                                   # runs 1-16 ended
        _ran(demo, "gc3", ids[k], t0 + k * CYCLE)
    _ran(demo, "gc3", ids[16], now - timedelta(minutes=9), running=True)
    _verdict(demo, "gc3", ids[1], t0 + CYCLE, 334.8, "gc3-qc-pass")
    for i in range(9):                                    # the samples before the failed QC
        sid = _sample(demo, "gc3", rows[2 + i]["name"], t0 + (2 + i) * CYCLE, f"gc3-before-{i}")
        cs_store.runs.update(ids[2 + i], sample_id=sid, db=demo.db)
    _verdict(demo, "gc3", ids[11], t0 + 11 * CYCLE, 329.1, "gc3-qc-fail")
    for k, key in ((12, "gc3-cal1"), (13, "gc3-cal2")):
        sid = _sample(demo, "gc3", CAL, t0 + k * CYCLE, key)
        cs_store.runs.update(ids[k], sample_id=sid, db=demo.db)
    _verdict(demo, "gc3", ids[14], t0 + 14 * CYCLE, 334.8, "gc3-b1-1")
    _verdict(demo, "gc3", ids[15], t0 + 15 * CYCLE, 335.1, "gc3-b1-2")
    cs_store.cs_instrument.start_qc_only("gc3", by="QC check", reason="qc-failed",
                                         at=_utc(t0 + 11 * CYCLE + timedelta(minutes=19)), db=demo.db)
    # ChemStation's own name for GC-3 differs from its display name: run setup item 2 offers "Use 'GC 3'"
    cs_store.agent_cs.record("gc3", _block("GC-3", "RUN", now, run={"id": ids[16], "state": "running"},
                                           sample=QC, inst_name="GC 3"), _utc(now), db=demo.db)


def build(root: Path, now: datetime | None = None) -> Demo:
    hub = ui_setup_demo.build(root)
    db = hub.db
    store.instruments.upsert({"id": "gc3", "name": "GC-3", "live_since": LIVE_SINCE,
                              "method_map": json.dumps(instruments.DEFAULT_METHOD_MAP)}, db=db)
    demo = Demo(hub=hub, db=db, now=now or datetime.now().astimezone())
    for iid in ("gc1", "gc2", "gc3"):
        _settings(db, iid)
        cs_store.inventory.replace(iid, [SIMDIS, "D7096.M"], seen_at=_utc(demo.now), db=db)
    cs_store.agent_cs.record("gc1", _block("GC-1", "STANDBY", demo.now), _utc(demo.now), db=db)
    _gc2(demo)
    _gc3(demo)
    return demo
```

- [ ] **Step 2: Write the failing seam test.** Create `tests/test_run_views_shape.py`:

```python
"""v9 lane U: the hub answers every field the run pages read (lane J's four
adapters; lane U contract notes 1-3), on a booted hub with the run fixture.
A name lane H changed fails here first: fix the adapter in run_view.js /
run_setup_logic.js and its node test, never the page."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

import run_ui_demo  # noqa: E402
from bootapp import booted, get, post  # noqa: E402
from hub_boot import SIMDIS  # noqa: E402


def test_the_hub_answers_the_fields_the_pages_read(tmp_path):
    demo = run_ui_demo.build(tmp_path)
    with booted(tmp_path) as (port, _proc, _data, _home):
        # the GC's sequences: which is active, which is the draft
        code, seqs = get(port, "/api/instruments/gc2/sequences")
        assert code == 200, seqs
        assert seqs["active_id"] == demo.seq["gc2"] and seqs["draft_id"] is None
        assert isinstance(seqs["sequences"], list)

        # GET /api/sequences/<id> (GCRunView.fromSequenceView)
        code, v = get(port, f"/api/sequences/{demo.seq['gc2']}")
        assert code == 200, v
        for k in ("sequence", "runs", "gate", "eta", "rack", "agent_live", "lease"):
            assert k in v, k
        assert v["sequence"]["instrument_name"] == "GC-2"
        for k in ("id", "instrument_id", "state", "paused_at", "paused_by", "pause_reason", "started_at", "ended_at"):
            assert k in v["sequence"], k
        assert len(v["runs"]) == 40
        for k in ("id", "position", "vial", "vial_pinned", "name", "kind", "state", "state_detail", "batch_id",
                  "added_in_qc_only", "started_at", "ended_at", "sample_id", "resolution", "resolved_by",
                  "offline", "verdict"):
            assert k in v["runs"][0], k
        qc = v["runs"][1]
        assert qc["kind"] == "qc" and qc["verdict"]["outcome"] == "pass"
        assert {"outcome", "reason", "cuts"} <= set(qc["verdict"])
        assert {"test", "value", "low", "high", "ok"} <= set(qc["verdict"]["cuts"][0])
        assert {"decision", "reason", "run_id", "item", "late"} <= set(v["gate"])
        assert {"finish_at", "minutes_left", "on_hold", "was_due_at"} <= set(v["eta"])
        assert set(v["rack"]) == {"tray_size", "blank_vial", "qc_vial", "cal_vial"}

        # GET /api/instruments/<id>/qc (GCRunView.fromQcView), QC only on GC-3
        code, q = get(port, "/api/instruments/gc3/qc")
        assert code == 200, q
        assert q["qc_only"] and q["qc_only"]["by"] == "QC check"
        failed = q.get("failed") or q.get("trigger")
        assert failed["outcome"] == "fail" and any(c["ok"] is False for c in failed["cuts"])
        assert failed.get("qc_name") == "AF26" or q["verdicts"][0]["qc_name"] == "AF26"
        before = q.get("samples_before_fail", q.get("samples_before"))
        assert sorted(s["lab_id"] for s in before) == [f"26-{1183 + i}" for i in range(9)]
        assert "batch" in q and "cal_runs" in q and "calibration" in q
        batch = q["batch"]["runs"] if isinstance(q["batch"], dict) else q["batch"]
        assert [r["id"] for r in batch] == demo.runs["gc3"][14:17]
        assert batch[0]["verdict"]["outcome"] == "pass"
        assert any(c["test"] == "90% Recovery" for c in batch[0]["verdict"]["cuts"])
        assert [r["id"] for r in q["cal_runs"]] == demo.runs["gc3"][12:14]

        # GET /api/instruments/<id>/chemstation (GCRunView.fromChemstation)
        code, cs = get(port, "/api/instruments/gc1/chemstation")
        assert code == 200, cs
        for k in ("block", "age_s", "live", "state", "since", "time_in_state_s"):
            assert k in cs, k
        assert cs["block"]["acq_status"] == "STANDBY"

        # GET /api/instruments/<id>/run-setup (GCRunSetupLogic.fromChecklist)
        code, rs = get(port, "/api/instruments/gc2/run-setup")
        assert code == 200, rs
        assert {"items", "done", "total", "trial", "trial_allowed", "control_enabled", "settings"} <= set(rs)
        assert rs["total"] == 10 and [i["item"] for i in rs["items"]] == list(range(1, 11))
        assert {"item", "title", "done", "detail", "who", "blocked_by"} <= set(rs["items"][0])
        assert rs["settings"]["default_method"] == SIMDIS
        assert "cs_inst_name" in rs["settings"]
        code, rs3 = get(port, "/api/instruments/gc3/run-setup")
        assert code == 200 and rs3["items"][1]["item"] == 2 and rs3["items"][1].get("action") == "use-cs-name"
        assert rs["items"][1].get("action") != "use-cs-name"          # GC-2's ChemStation says "GC-2"

        # GET /api/alerts/settings (alerts_settings.js)
        code, al = get(port, "/api/alerts/settings")
        assert code == 200
        assert {"server", "topic", "has_token", "events", "test_sent_at", "subscribe_url"} <= set(al)
        assert al["topic"] is None                       # contract note 7: no topic in a test hub

        # POST /api/sequences/check: {instrument_id, runs, method}; no side effects
        code, ck = post(port, "/api/sequences/check", {
            "instrument_id": "gc1", "method": SIMDIS,
            "runs": [{"name": "Blank", "kind": "blank", "vial": None}, {"name": "26-1", "kind": "sample", "vial": None}]})
        assert code == 200, ck
        assert {"ok", "errors", "notes", "vials"} <= set(ck)
        assert get(port, "/api/instruments/gc1/sequences")[1]["draft_id"] is None

        # lane U's read route (contract note 2)
        code, m = get(port, "/api/instruments/gc1/chemstation/methods")
        assert code == 200, m
        assert m["instrument_id"] == "gc1"
        assert m["methods"] == ["D7096.M", SIMDIS]
        assert "2887 T90" in m["result_columns"] and len(m["result_columns"]) == 26
        assert get(port, "/api/instruments/nope/chemstation/methods")[0] == 404
        assert get(port, "/api/instruments/gc1/chemstation/methods", auth=False)[0] == 401
```

- [ ] **Step 3: Run it and see it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_run_views_shape.py -q`
Expected: FAIL at `code, m = get(port, "/api/instruments/gc1/chemstation/methods")` with `assert 404 == 200` (the route does not exist yet). Every assertion above it passes. If one above it fails, a field lane H serves differs from what the adapters read: change the adapter in `static/js/run_view.js` or `static/js/run_setup_logic.js` (and its node test) to lane H's name, and the matching line of this test, then run again; never rename a server field from here.

- [ ] **Step 4: Add the route.** In `sequences_api.py`, add `import admin_auth`, `import cs_settings`, `import cs_store` and `import store` to its imports where they are not already there, and add this route after the route serving `GET /api/instruments/<iid>/chemstation`:

```python
@bp.route("/api/instruments/<iid>/chemstation/methods", methods=["GET"])
def api_chemstation_methods(iid):
    """v9 lane U: the GC PC's method names (its latest inventory) and the
    result columns a QC test can be paired with, for the builder's method
    select and run setup items 4 and 5. Session, read-only."""
    db = admin_auth.hub_db()
    if store.instruments.get(iid, db=db) is None:
        return jsonify({"error": f"unknown instrument {iid!r}"}), 404
    return jsonify({"instrument_id": iid, "methods": sorted(cs_store.inventory.names(iid, db=db)),
                    "result_columns": list(cs_settings.RESULT_COLUMNS)})
```

(`jsonify` is already imported there for lane H's routes; if not, add it to the `from flask import …` line.) In `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md`, inside the route-fate table, add this row right after the row for `` `/api/instruments/<iid>/chemstation` ``:

```markdown
| `/api/instruments/<iid>/chemstation/methods` | GET | new | session | v9 lane U `sequences_api`: the GC PC's method names (`cs_inventory`, sorted) and `cs_settings.RESULT_COLUMNS`, for the builder's and run setup's selects → `{instrument_id, methods, result_columns}`; 404 unknown id |
```

- [ ] **Step 5: Run it and the route fates.**

Run: `python -m pytest -p no:cacheprovider tests/test_run_views_shape.py tests/test_route_fates.py -q`
Expected: `passed` for both files.

- [ ] **Step 6: Commit.**

```bash
git add tests/run_ui_demo.py tests/test_run_views_shape.py sequences_api.py docs/superpowers/plans/2026-09-28-phase2-T4-routes.md
git commit -m "v9 U: run fixture, view-shape seam test, the methods read route

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U2: `run.css`, held to the checked tokens

**Files:** Create `static/css/run.css`; Modify `tests/test_ui_contrast.py`.

- [ ] **Step 1: Write the failing test.** In `tests/test_ui_contrast.py`, add these two pairs to `PAIRS`, right after the line `    ("--text-muted-sunken", ["--bg-card", "--bg-active"], TEXT, "an empty cell in that row"),`:

```python
    # v9 lane U: the run pages (run.css): the builder sheet's notes and a clashing vial
    ("--warn-text", ["--bg-elevated"], TEXT, "a builder row's note"),
    ("--pill-error-fg", ["--bg-elevated", "--bad-soft"], TEXT, "a clashing vial number in the builder"),
```

and add `run.css` to `PAGE_CSS`, replacing its last two lines:

```python
            # v8.2: the Learn page
            ROOT / "static" / "css" / "learn.css"]
```

with:

```python
            # v8.2: the Learn page
            ROOT / "static" / "css" / "learn.css",
            # v9 lane U: the run page, the builder, run setup
            ROOT / "static" / "css" / "run.css"]
```

- [ ] **Step 2: Run it and see it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_contrast.py -q`
Expected: FAIL `test_the_new_pages_use_tokens_only[run.css]` with `FileNotFoundError` (the two new pairs pass in both themes).

- [ ] **Step 3: Write the stylesheet.** Create `static/css/run.css`:

```css
/* run.css (v9 lane U): a GC's run page (layout C: the tray over a timeline,
   the run list beside), the sequence builder sheet, the run setup page and
   the shared confirm dialog, on tokens.css + shell.css + gc_pages.css.

   Colour only for status (spec "Visual system"). A soft status tint is
   painted as `linear-gradient(tint, tint), <opaque base>`: the browser shows
   the tint over the base, and the token pair test (tests/test_ui_contrast.py)
   checks exactly that composite. Text colours are checked tokens only. */

/* ── the page frame ─────────────────────────────────────────────────── */
.run { display: grid; gap: var(--s4); align-content: start; }
.run-bar {
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3);
    padding: var(--s3) var(--s4);
}
.run-gc { font-size: var(--fs-lg); font-weight: 650; margin-right: var(--s1); }
.run-bar .spacer { flex: 1; }
.pill.run { background: var(--ink); color: var(--ink-fg); }
.run-eta { text-align: right; line-height: 1.2; min-width: 0; }
.run-eta .big { font-size: var(--fs-lg); font-weight: 620; }
.run-eta .sm { font-size: var(--fs-xs); color: var(--text-muted); }
.run-actions { display: flex; flex-wrap: wrap; gap: var(--s2); }

/* one line that says why the next vial waits, and the way out */
.run-note {
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3);
    padding: var(--s3) var(--s4); border-radius: var(--radius-md); font-size: var(--fs-sm);
    background: var(--bg-sunken); color: var(--text);
}
.run-note[data-tone="warn"] {
    background: linear-gradient(var(--warn-soft), var(--warn-soft)), var(--bg-card); color: var(--pill-held-fg);
}
.run-note[data-tone="bad"] {
    background: linear-gradient(var(--bad-soft), var(--bad-soft)), var(--bg-card); color: var(--pill-error-fg);
}
.run-note .note-text { flex: 1 1 320px; min-width: 0; overflow-wrap: anywhere; }
.run-note .btn { flex: none; }

/* the QC-only banner: the failed cuts against LEM's limits */
.qc-banner {
    display: flex; gap: var(--s4); align-items: flex-start; padding: var(--s4) var(--s5);
    border-radius: var(--radius-card); border: 1px solid var(--bad);
    background: linear-gradient(var(--bad-soft), var(--bad-soft)), var(--bg-card); color: var(--pill-error-fg);
}
.qc-banner .ic {
    width: 28px; height: 28px; flex: none; border-radius: 50%; display: grid; place-items: center;
    background: var(--st-error); color: var(--text-inverse); font-weight: 700;
}
.qc-banner h2 { font-size: var(--fs-lg); margin-bottom: var(--s1); }
.qc-banner p { margin: 0; font-size: var(--fs-sm); line-height: 1.5; }
.qc-banner .qb-body { min-width: 0; flex: 1; }
.cuts-tbl { width: auto; margin-top: var(--s3); background: var(--bg-card); color: var(--text); border-radius: var(--radius-sm); }
.cuts-tbl th, .cuts-tbl td { padding: 4px var(--s3); text-align: right; }
.cuts-tbl th:first-child, .cuts-tbl td:first-child { text-align: left; }
.cuts-tbl tr.out td { color: var(--st-error); font-weight: 700; }

/* idle: the GC's live state and New sequence */
.run-idle { padding: var(--s5); display: grid; gap: var(--s3); }
.run-idle h2 { font-size: var(--fs-lg); }
.run-idle .state { display: flex; align-items: center; gap: var(--s2); margin: 0; }
.run-idle .history { margin: 0; padding: 0; list-style: none; font-size: var(--fs-sm); }
.run-idle .history li { padding: 6px 0; border-top: 1px solid var(--border-light); color: var(--text-muted); }

/* layout C: the tray over the timeline on the left, the run list beside */
.run-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: var(--s4); align-items: start; }
.run-grid.solo { grid-template-columns: minmax(0, 1fr); }
.run-left, .run-right { display: grid; gap: var(--s4); min-width: 0; align-content: start; }
.run .card { min-width: 0; }
.cap { font-size: var(--fs-xs); font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: .05em; margin: 0 0 var(--s2); }
.run-rack, .run-tl, .run-list, .qc-card, .before-card { padding: var(--s4); }

/* ── the tray: one circle per vial ───────────────────────────────────── */
.rack-wrap { display: flex; flex-wrap: wrap; gap: var(--s4); align-items: flex-start; }
.tray {
    --v: 26px;
    display: grid; grid-template-columns: repeat(10, var(--v)); gap: 5px; padding: 10px;
    background: var(--bg-sunken); border-radius: var(--radius-md); width: max-content; max-width: 100%;
    list-style: none; margin: 0;
}
.vial {
    width: var(--v); height: var(--v); border-radius: 50%; display: grid; place-items: center;
    font-size: calc(var(--v) * 0.38); line-height: 1; font-variant-numeric: tabular-nums;
    background: var(--bg-card); color: var(--text-muted); border: 1px solid var(--border);
}
.vial[data-state="waiting"], .vial[data-state="loaded"], .vial[data-state="qc-only-wait"] {
    color: var(--text); font-weight: 600; border: 1.5px solid var(--border-strong);
}
.vial[data-state="qc-only-wait"] { border: 1.5px dashed var(--warn); }
.vial[data-state="running"] {
    background: var(--ink); color: var(--ink-fg); font-weight: 700; border: 2px solid var(--ink);
    box-shadow: 0 0 0 4px var(--accent-glow); animation: vial-pulse 1.6s infinite;
}
@keyframes vial-pulse { 50% { box-shadow: 0 0 0 7px var(--accent-soft); } }
.vial[data-state="done"] {
    background: linear-gradient(var(--good-soft), var(--good-soft)), var(--bg-card); color: var(--pill-final-fg);
    border: 1.5px solid var(--st-final);
}
.vial[data-state="before-fail"] {
    background: linear-gradient(var(--warn-soft), var(--warn-soft)), var(--bg-card); color: var(--pill-held-fg);
    border: 2px solid var(--warn); font-weight: 700;
}
.vial[data-state="qc-fail"] { background: var(--st-error); color: var(--text-inverse); border: 2px solid var(--st-error); font-weight: 700; }
.vial[data-state="problem"], .vial[data-state="clash"] {
    background: linear-gradient(var(--bad-soft), var(--bad-soft)), var(--bg-card); color: var(--pill-error-fg);
    border: 2px solid var(--bad); font-weight: 700;
}
/* the kind's ring: Blank dashed, QC thick, CAL double */
.vial.k-blank, .vial[data-state="blank"] { border-style: dashed; border-width: 1.5px; border-color: var(--ink); color: var(--text); }
.vial.k-qc, .vial[data-state="qc"] { border: 2.5px solid var(--ink); color: var(--text); font-weight: 700; }
.vial.k-cal, .vial[data-state="cal"] { border: 3px double var(--ink); color: var(--text); font-weight: 700; }
.vial[data-state="running"].k-qc, .vial[data-state="running"].k-blank, .vial[data-state="running"].k-cal { color: var(--ink-fg); }
.vial[data-state="done"].k-qc, .vial[data-state="done"].k-blank, .vial[data-state="done"].k-cal { color: var(--pill-final-fg); border-color: var(--st-final); }
.vial[data-state="qc-fail"].k-qc { color: var(--text-inverse); border-color: var(--st-error); }
.vial[data-state="empty"] { font-weight: 400; }
.vial.hl { outline: 2px solid var(--accent); outline-offset: 2px; }
.legend { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; font-size: var(--fs-xs); color: var(--text-muted); }
.legend li { display: flex; align-items: center; gap: var(--s2); }
.legend .vial { --v: 14px; font-size: 0; animation: none; box-shadow: none; }
.rack-note { font-size: var(--fs-xs); color: var(--text-muted); margin: var(--s2) 0 0; max-width: 320px; }

/* ── the timeline: one block per run, in order ───────────────────────── */
.tl-track { display: flex; gap: 2px; margin: 0; padding: 0; list-style: none; }
.tl-blk {
    flex: 1 1 0; min-width: 4px; height: 24px; border-radius: 4px; display: grid; place-items: center;
    font-size: 10px; font-weight: 600; overflow: hidden; white-space: nowrap;
    background: var(--bg-card); color: var(--text); border: 1px solid var(--border);
}
.tl-blk[data-state="done"] { background: linear-gradient(var(--good-soft), var(--good-soft)), var(--bg-card); color: var(--pill-final-fg); border-color: var(--st-final); }
.tl-blk[data-state="running"] { background: var(--ink); color: var(--ink-fg); border-color: var(--ink); }
.tl-blk[data-state="before-fail"] { background: linear-gradient(var(--warn-soft), var(--warn-soft)), var(--bg-card); color: var(--pill-held-fg); border-color: var(--warn); }
.tl-blk[data-state="qc-fail"] { background: var(--st-error); color: var(--text-inverse); border-color: var(--st-error); }
.tl-blk[data-state="problem"] { background: linear-gradient(var(--bad-soft), var(--bad-soft)), var(--bg-card); color: var(--pill-error-fg); border-color: var(--bad); }
.tl-blk[data-state="qc-only-wait"] { border: 1.5px dashed var(--warn); }
.tl-blk[data-state="skipped"] { color: var(--text-muted); border-style: dotted; }
.tl-blk.k-qc { border-width: 2px; border-color: var(--ink); }
.tl-blk[data-leased="true"] { border-style: dashed; }
.tl-blk.hl { outline: 2px solid var(--accent); outline-offset: 1px; }
.tl-caption { margin: var(--s2) 0 0; font-size: var(--fs-xs); color: var(--text-muted); }

/* ── the run list ────────────────────────────────────────────────────── */
.list-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); margin-bottom: var(--s2); }
.list-head .cap { margin: 0; }
.list-head .spacer { flex: 1; }
.list-scroll { max-height: 560px; overflow: auto; border-top: 1px solid var(--border-light); }
.runs-tbl th { position: sticky; top: 0; z-index: 1; background: var(--bg-card); }
.runs-tbl td { padding: 6px var(--s2); }
.runs-tbl th { padding: 6px var(--s2); }
.runs-tbl .m { color: var(--text-muted); }
.runs-tbl .name { font-weight: 550; overflow-wrap: anywhere; }
.runs-tbl tr.now td { background: var(--bg-active); font-weight: 600; }
.runs-tbl tr.now .m { color: var(--text-muted-sunken); }
.runs-tbl tr.hl td:first-child { box-shadow: inset 3px 0 0 var(--accent); }
.st-final { color: var(--pill-final-fg); }
.st-held { color: var(--pill-held-fg); }
.st-error { color: var(--st-error); }
.st-run { color: var(--text); font-weight: 650; }
.marks { display: inline-flex; flex-wrap: wrap; gap: 4px; margin-left: var(--s1); }
.mark { font-size: 11px; padding: 0 6px; border-radius: var(--radius-pill); background: var(--bg-sunken); color: var(--text-muted-sunken); white-space: nowrap; }
.row-actions { display: flex; flex-wrap: wrap; gap: 4px; justify-content: flex-end; }
.grip {
    border: 0; background: transparent; color: var(--text-muted); cursor: grab; padding: 2px 4px;
    font: inherit; letter-spacing: -2px; border-radius: var(--radius-sm);
}
.grip:disabled { cursor: default; opacity: .4; }
tr.dragging td { opacity: .45; }
tr.drop-above td { box-shadow: inset 0 2px 0 var(--ink); }

/* ── QC only: "Get GC-2 back to green" ───────────────────────────────── */
.qc-card h2, .before-card h2 { font-size: var(--fs-md); margin-bottom: var(--s2); }
.stages { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 0 0 var(--s3); padding: 0; list-style: none; font-size: var(--fs-xs); }
.stg { padding: 3px 10px; border-radius: var(--radius-pill); background: var(--bg-sunken); color: var(--text-muted-sunken); font-weight: 550; }
.stg[data-state="done"] { background: linear-gradient(var(--good-soft), var(--good-soft)), var(--bg-card); color: var(--pill-final-fg); }
.stg[data-state="on"] { background: var(--ink); color: var(--ink-fg); }
.stg .note { font-weight: 400; }
.qsec { border-top: 1px solid var(--border-light); padding: var(--s3) 0 var(--s2); display: grid; gap: var(--s2); }
.qsec h3 { font-size: var(--fs-sm); font-weight: 650; margin: 0; }
.qsec .caption { margin: 0; }
.att { width: 100%; }
.att td, .att th { padding: 5px var(--s2); }
.att tr.current td { font-weight: 600; }
.att tr.current td:first-child { box-shadow: inset 3px 0 0 var(--st-final); }
.stepper { display: inline-flex; align-items: center; border: 1px solid var(--border); border-radius: var(--radius-pill); overflow: hidden; }
.stepper button { border: 0; background: var(--bg-card); color: var(--text); width: 32px; height: 30px; font: inherit; cursor: pointer; }
.stepper button:disabled { opacity: .5; cursor: default; }
.stepper output { min-width: 28px; text-align: center; font-weight: 650; }
.card-msg { font-size: var(--fs-sm); margin: 0; }
.card-msg.err { color: var(--st-error); }

/* ── the sequence builder (a sheet over the run page) ────────────────── */
.gc dialog.sheet.builder {
    width: min(1180px, calc(100vw - 32px)); max-width: none; height: min(860px, calc(100vh - 32px));
    padding: 0; display: none; flex-direction: column; overflow: hidden;
}
.gc dialog.sheet.builder[open] { display: flex; }
.b-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border-light); }
.b-bar h2 { font-size: var(--fs-lg); margin: 0; }
.b-bar .spacer { flex: 1; }
.gc .b-bar select { height: 32px; }
.b-problems { margin: 0; padding: var(--s2) var(--s4); list-style: none; display: grid; gap: 4px; font-size: var(--fs-sm); color: var(--st-error); border-bottom: 1px solid var(--border-light); }
.b-body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--s4); padding: var(--s4); position: relative; overflow: auto; }
.b-panel { display: flex; flex-direction: column; min-height: 0; border: 1px solid var(--border-light); border-radius: var(--radius-md); overflow: hidden; }
.b-tools { display: flex; flex-wrap: wrap; gap: var(--s2); padding: var(--s2) var(--s3); border-bottom: 1px solid var(--border-light); background: var(--bg-sunken); align-items: center; }
.b-scan-wrap { flex: 1 1 240px; display: flex; min-width: 0; }
.gc .b-scan { flex: 1; min-width: 0; border: 1.5px solid var(--ink); }
.b-where { font-size: var(--fs-xs); color: var(--text-muted); padding: 6px var(--s3); border-bottom: 1px solid var(--border-light); display: flex; flex-wrap: wrap; gap: var(--s2); align-items: center; }
.b-where button, .b-tbl tr.marker button { border: 0; background: none; padding: 0; font: inherit; color: var(--text); text-decoration: underline; cursor: pointer; }
.b-scroll { flex: 1; min-height: 160px; overflow: auto; }
.b-tbl td { padding: 3px var(--s2); white-space: nowrap; }
.b-tbl th { position: sticky; top: 0; z-index: 1; background: var(--bg-elevated); padding: 6px var(--s2); }
.b-tbl .num { color: var(--text-muted); width: 28px; }
.b-tbl .lab { font-weight: 550; }
.gc .b-tbl input.vial-in {
    width: 56px; height: 28px; padding: 0 6px; border: 1px solid transparent; background: transparent;
    color: var(--text-muted); border-radius: var(--radius-sm); font-variant-numeric: tabular-nums;
}
.gc .b-tbl input.vial-in:hover { border-color: var(--border); }
.gc .b-tbl input.vial-in:focus-visible { border-color: var(--border-focus); background: var(--bg-card); color: var(--text); }
.gc .b-tbl input.vial-in.set { color: var(--text); font-weight: 700; }
.gc .b-tbl input.vial-in.clash {
    color: var(--pill-error-fg); border-color: var(--bad);
    background: linear-gradient(var(--bad-soft), var(--bad-soft)), var(--bg-elevated);
}
.gc .b-tbl select.kind-sel { height: 28px; padding: 0 6px; }
.b-note { white-space: normal; font-size: var(--fs-xs); color: var(--warn-text); min-width: 120px; }
.b-note.bad { color: var(--st-error); }
.b-tbl .icon { border: 0; background: none; color: var(--text-muted); font: inherit; font-size: 16px; width: 28px; height: 28px; border-radius: var(--radius-sm); cursor: pointer; }
.b-tbl .icon:hover { background: var(--bg-hover); color: var(--text); }
.b-tbl tr.marker td { padding: 2px var(--s2); }
.b-tbl tr.marker .marker-line {
    display: flex; align-items: center; gap: var(--s2); min-height: 26px; padding: 0 var(--s2);
    border: 1.5px dashed var(--border-strong); border-radius: var(--radius-sm); font-size: var(--fs-xs); color: var(--text);
}
.b-foot { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s3); align-items: center; padding: var(--s2) var(--s3); border-top: 1px solid var(--border-light); font-size: var(--fs-xs); color: var(--text-muted); }
.b-foot .spacer { flex: 1; }
.b-side { display: grid; gap: var(--s3); align-content: start; }
.b-side .tray { --v: 24px; }
.b-help { font-size: var(--fs-xs); color: var(--text-muted); margin: 0; max-width: 300px; line-height: 1.45; }
.b-drawer {
    position: absolute; top: 0; right: 0; bottom: 0; width: min(380px, 100%); z-index: 5;
    background: var(--bg-elevated); border-left: 1px solid var(--border-light); box-shadow: var(--e3);
    display: flex; flex-direction: column;
}
.b-drawer[hidden] { display: none; }
.lv-head { padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border-light); display: flex; flex-wrap: wrap; gap: var(--s2); align-items: center; }
.lv-head h3 { flex: 1; font-size: var(--fs-md); margin: 0; }
.lv-head .caption { flex-basis: 100%; margin: 0; }
.gc .lv-head input[type="date"] {
    height: 32px; padding: 0 var(--s2); border: 1px solid var(--border); border-radius: var(--radius-md);
    background: var(--bg-card); color: var(--text); font: inherit;
}
.lv-list { flex: 1; overflow: auto; margin: 0; padding: 0; list-style: none; font-size: var(--fs-sm); }
.lv-list label { display: flex; gap: var(--s2); align-items: flex-start; padding: var(--s2) var(--s4); border-bottom: 1px solid var(--border-light); cursor: pointer; color: var(--text); }
.lv-list label.off { color: var(--text-muted); cursor: default; }
.lv-list .sub { display: block; font-size: var(--fs-xs); color: var(--text-muted); }
.lv-list .empty { padding: var(--s4); color: var(--text-muted); }
.lv-foot { padding: var(--s3) var(--s4); border-top: 1px solid var(--border-light); display: flex; gap: var(--s2); align-items: center; }
.lv-foot .spacer { flex: 1; }

/* ── the run setup page ──────────────────────────────────────────────── */
.rs-wrap { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: var(--s6); align-items: start; }
.rs-intro { font-size: var(--fs-sm); color: var(--text-muted); line-height: 1.55; position: sticky; top: calc(var(--topbar-h) + var(--s4)); }
.rs-intro h2 { font-size: var(--fs-lg); color: var(--text); margin-bottom: var(--s2); }
.rs-intro .progress { margin: var(--s3) 0 var(--s1); }
.rs-list { list-style: none; margin: 0; padding: 0; }
.rs-item { display: grid; grid-template-columns: 26px minmax(0, 1fr) minmax(120px, auto); gap: var(--s3); padding: var(--s4); border-bottom: 1px solid var(--border-light); }
.rs-item:last-child { border-bottom: 0; }
.rs-item.current { box-shadow: inset 3px 0 0 var(--ink); }
.rs-g {
    width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; font-weight: 700;
    border: 1.5px solid var(--border-strong); color: var(--text-muted); background: var(--bg-card);
}
.rs-g[data-state="done"] { background: var(--ink); border-color: var(--ink); color: var(--ink-fg); }
.rs-g[data-state="current"] { border: 2px solid var(--ink); color: var(--text); }
.rs-g[data-state="blocked"] { border-style: dashed; }
.rs-t { min-width: 0; display: grid; gap: var(--s2); align-content: start; }
.rs-t h3 { font-size: var(--fs-md); font-weight: 620; margin: 0; }
.rs-d { margin: 0; font-size: var(--fs-sm); color: var(--text-muted); line-height: 1.5; overflow-wrap: anywhere; }
.rs-who { font-size: var(--fs-xs); color: var(--text-muted); text-align: right; overflow-wrap: anywhere; }
.rs-fields { display: grid; grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); gap: var(--s2) var(--s3); }
.rs-fields .wide { grid-column: span 2; }
.gc .rs-fields input, .gc .rs-fields select { width: 100%; }
.rs-mini { width: auto; max-width: 100%; }
.rs-mini th, .rs-mini td { padding: 4px var(--s3) 4px 0; }
.rs-mini .ok { color: var(--pill-final-fg); }
.rs-mini .bad { color: var(--st-error); }
.rs-tries { margin: 0; padding: 0; list-style: none; font-size: var(--fs-sm); display: grid; gap: 2px; }
.rs-tries li { display: flex; gap: var(--s2); }
.rs-tries b { font-weight: 550; min-width: 160px; }
.rs-msg { font-size: var(--fs-sm); margin: 0; color: var(--text-muted); }
.rs-msg.err { color: var(--st-error); }
.rs-msg.ok { color: var(--pill-final-fg); }
.rs-timeline { max-height: 280px; overflow: auto; }

/* the requeue chooser and the confirm dialog */
.pick-list { list-style: none; margin: 0 0 var(--s3); padding: 0; max-height: 50vh; overflow: auto; }
.pick-list label { display: flex; gap: var(--s2); padding: 6px 0; border-bottom: 1px solid var(--border-light); color: var(--text); }

/* ── narrower screens ────────────────────────────────────────────────── */
@media (max-width: 1099.98px) {
    .run-grid { grid-template-columns: minmax(0, 1fr); }
    .rs-wrap { grid-template-columns: minmax(0, 1fr); gap: var(--s4); }
    .rs-intro { position: static; }
    .b-body { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 759.98px) {
    .run-bar { padding: var(--s3); }
    .run-eta { text-align: left; flex-basis: 100%; }
    .run-actions { flex-basis: 100%; }
    .run-actions .btn { flex: 1 1 auto; }
    .run-rack, .run-tl, .run-list, .qc-card, .before-card { padding: var(--s3); }
    .tray { --v: 26px; gap: 4px; padding: 8px; }
    .qc-banner { padding: var(--s3); gap: var(--s3); }
    .gc dialog.sheet.builder { width: 100%; height: calc(100dvh - var(--s6)); }
    .b-body { padding: var(--s3); }
    .rs-item { grid-template-columns: 26px minmax(0, 1fr); }
    .rs-who { grid-column: 2; text-align: left; }
    .rs-fields .wide { grid-column: auto; }
    .rs-tries li { flex-direction: column; gap: 0; }
}
```

- [ ] **Step 4: Run it.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_contrast.py tests/test_ui_v31_static.py -q`
Expected: all passed (no literal colour in `run.css`; every `color:` is a checked token; `--text-subtle` is not a text colour).

- [ ] **Step 5: Commit.**

```bash
git add static/css/run.css tests/test_ui_contrast.py
git commit -m "v9 U: run.css (tray, timeline, run list, QC card, builder, run setup) on checked tokens

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U3: The shared confirm dialog (`_confirm_dialog.html`, `confirm_dialog.js`)

**Files:** Create `templates/_confirm_dialog.html`, `static/js/confirm_dialog.js`; Modify `tests/test_ui_v31_static.py`.

- [ ] **Step 1: Write the failing test.** In `tests/test_ui_v31_static.py`, replace the `JS` and `TEMPLATES` lists with:

```python
JS = ["ui_logic.js", "shell.js", "live_adapter.js", "instrument_actions.js", "instruments_home.js",
      "instrument_detail.js", "setup_guide.js", "hub_admin.js", "admin_page.js", "calibration.js",
      "samples_router.js", "samples_logic.js", "samples_page.js", "compare_logic.js", "compare_view.js", "report_queue.js",
      "mobile.js", "distill_curve.js",
      # v9 lanes J and U: the run pages
      "sequence_logic.js", "run_view.js", "run_setup_logic.js", "confirm_dialog.js"]
TEMPLATES = ["_layout.html", "_shell.html", "instruments_home.html", "instrument_detail.html",
             "setup_guide.html", "instrument_missing.html", "hub_admin.html", "calibration.html",
             "samples.html", "_compare_assets.html", "_confirm_dialog.html"]
```

- [ ] **Step 2: Run it and see it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_v31_static.py -q`
Expected: FAIL `test_no_html_sinks_in_the_new_scripts` and `test_no_inline_script_in_the_new_templates` with `FileNotFoundError` naming `confirm_dialog.js` / `_confirm_dialog.html`.

- [ ] **Step 3: Write the partial.** Create `templates/_confirm_dialog.html`:

```html
{#- v9 lane U: the run pages' one confirm dialog (static/js/confirm_dialog.js,
    GCConfirm.ask). A typed confirm (the GC's name) for cancel, abort and the
    trial; a line of text (a reason, a test's name); a box to tick ("someone is
    at the PC"); or plain OK / Cancel. Text only; no inline script. -#}
<dialog class="sheet" id="confirm-dialog" data-testid="confirm-dialog" aria-labelledby="cf-title">
  <form method="dialog" class="form" id="cf-form">
    <h2 id="cf-title"></h2>
    <p id="cf-text"></p>
    <label class="field" id="cf-typed-wrap" hidden><span id="cf-typed-label"></span>
      <input type="text" id="cf-typed" data-testid="confirm-typed" autocomplete="off" spellcheck="false"></label>
    <label class="field" id="cf-input-wrap" hidden><span id="cf-input-label"></span>
      <input type="text" id="cf-input" data-testid="confirm-input" autocomplete="off" spellcheck="false" maxlength="200"></label>
    <label class="check" id="cf-check-wrap" hidden><input type="checkbox" id="cf-check" data-testid="confirm-check">
      <span id="cf-check-label"></span></label>
    <div class="actions">
      <button type="button" class="btn" id="cf-cancel" data-testid="confirm-cancel">Cancel</button>
      <button type="submit" class="btn btn-primary" id="cf-ok" data-testid="confirm-ok">OK</button>
    </div>
  </form>
</dialog>
```

- [ ] **Step 4: Write the script.** Create `static/js/confirm_dialog.js`:

```js
/* confirm_dialog.js (v9 lane U): GCConfirm.ask(opts) -> Promise<null | {typed, input, checked}>
   on the page's #confirm-dialog (templates/_confirm_dialog.html).
     opts.title, opts.text      the question and what happens (plain words)
     opts.ok                    the button's words ("OK")
     opts.danger                the button reads as a danger action
     opts.typed                 the GC's display name: OK waits until it is typed (any case,
                                GCRunSetupLogic.typedMatches: the routes' rule)
     opts.typedLabel            the field's label ("Type GC-2 to confirm")
     opts.input                 a label for a line of text (a reason, a name)
     opts.inputRequired         OK waits until the line holds something
     opts.check                 a label for a box OK waits on ("Someone is at the PC")
   null when cancelled (Cancel, Escape). Every string is set with textContent. */
(function (root) {
    'use strict';
    const $ = (id) => document.getElementById(id);

    function ask(opts) {
        const o = opts || {};
        const dlg = $('confirm-dialog');
        if (!dlg) return Promise.resolve(null);
        const RS = root.GCRunSetupLogic;
        return new Promise((resolve) => {
            const form = $('cf-form');
            const typed = $('cf-typed');
            const input = $('cf-input');
            const check = $('cf-check');
            const ok = $('cf-ok');
            const cancel = $('cf-cancel');
            $('cf-title').textContent = o.title || 'Are you sure?';
            $('cf-text').textContent = o.text || '';
            $('cf-typed-wrap').hidden = !o.typed;
            $('cf-typed-label').textContent = o.typedLabel || ('Type ' + (o.typed || '') + ' to confirm');
            typed.value = '';
            $('cf-input-wrap').hidden = !o.input;
            $('cf-input-label').textContent = o.input || '';
            input.value = o.inputValue || '';
            $('cf-check-wrap').hidden = !o.check;
            $('cf-check-label').textContent = o.check || '';
            check.checked = false;
            ok.textContent = o.ok || 'OK';
            ok.className = 'btn ' + (o.danger ? 'btn-danger' : 'btn-primary');

            function ready() {
                const t = !o.typed || (RS ? RS.typedMatches(typed.value, o.typed)
                    : typed.value.trim().toLowerCase() === String(o.typed).trim().toLowerCase());
                const i = !o.input || !o.inputRequired || input.value.trim() !== '';
                const c = !o.check || check.checked;
                ok.disabled = !(t && i && c);
            }
            let done = false;
            function finish(value) {
                if (done) return;
                done = true;
                form.removeEventListener('submit', onSubmit);
                cancel.removeEventListener('click', onCancel);
                dlg.removeEventListener('cancel', onCancel);
                typed.removeEventListener('input', ready);
                input.removeEventListener('input', ready);
                check.removeEventListener('change', ready);
                if (dlg.open) dlg.close();
                resolve(value);
            }
            function onSubmit(ev) {
                ev.preventDefault();
                ready();
                if (ok.disabled) return;
                finish({ typed: typed.value.trim(), input: input.value.trim(), checked: check.checked });
            }
            function onCancel(ev) { if (ev) ev.preventDefault(); finish(null); }
            form.addEventListener('submit', onSubmit);
            cancel.addEventListener('click', onCancel);
            dlg.addEventListener('cancel', onCancel);
            typed.addEventListener('input', ready);
            input.addEventListener('input', ready);
            check.addEventListener('change', ready);
            ready();
            if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
            (o.typed ? typed : (o.input ? input : ok)).focus();
        });
    }

    root.GCConfirm = { ask };
})(window);
```

- [ ] **Step 5: Run it.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_v31_static.py -q`
Expected: passed (lane J's three modules and this one hold no HTML sink; the partial has no inline script or handler).

- [ ] **Step 6: Commit.**

```bash
git add templates/_confirm_dialog.html static/js/confirm_dialog.js tests/test_ui_v31_static.py
git commit -m "v9 U: the run pages' confirm dialog (typed GC name, a reason, a box to tick)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```


### Task U4: The run page (`run.html`, `run_page.js`): idle, running, QC only, the lease

**Files:** Create `templates/run.html`, `static/js/run_page.js`, `tests/test_ui_run_smoke.py`; Modify `tests/test_ui_v31_static.py`.

- [ ] **Step 1: Write the failing Selenium test.** Create `tests/test_ui_run_smoke.py` (Tasks U5–U10 add tests to it):

```python
"""v9 lane U in a real browser: a GC's run page (idle, running, QC only), the
sequence builder, run setup and Settings → Alerts, keyed on data-testid.
Every page in both themes at 1366x768, 1440x900 and 390 px: no sideways
scroll, nothing under the version badge, WCAG AA on every visible text.

The hub is tests/run_ui_demo.py's (GC-1 idle, GC-2 running, GC-3 QC only);
nothing sets an ntfy topic in it and no test presses Send test (lane U
contract note 7). Skipped when selenium or a Chrome/chromedriver can't be
started. Screenshots go to GC_UI_SHOTS when it is set.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")
pytest.importorskip("selenium.webdriver")

import run_ui_demo  # noqa: E402
import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, get, setup_admin  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS, THEMES, _driver, _errors, _js, _wait  # noqa: E402
from test_ui_shell_admin_smoke import BADGE_OVERLAP_JS, _frame_checks  # noqa: E402
from ui_wait import click_when_ready  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")
DESKTOP = [(1366, 768), (1440, 900)]
PHONE = (390, 844)


def _shot(drv, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / name))


def _size(drv, size):
    w, h = size
    if size != PHONE:
        drv.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        drv.set_window_size(w, h)
        return
    drv.set_window_size(600, h + 120)            # headless Chrome keeps windows at least 500 wide
    drv.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                        {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": True})


def _open(drv, port, path, theme="light", size=(1440, 900)):
    _size(drv, size)
    drv.get(f"http://127.0.0.1:{port}/static/favicon.svg")
    _js(drv, "localStorage.setItem('gc.theme', arguments[0]); localStorage.removeItem('gc.sidebar');", theme)
    drv.get(f"http://127.0.0.1:{port}{path}")


def _frame(drv, theme, size, where):
    """The shell's checks at a desktop size; at 390 px: no sideways scroll,
    nothing under the badge at the page's end, AA."""
    if size != PHONE:
        _frame_checks(drv, theme, size[0], where)
        return
    assert _js(drv, "return document.documentElement.dataset.theme;") == theme, where
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;")), where
    _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
    time.sleep(0.15)
    assert _js(drv, BADGE_OVERLAP_JS) == [], where
    _js(drv, "window.scrollTo(0, 0);")
    assert _js(drv, CONTRAST_JS) == [], where


def _run_ready(drv):
    return _wait(lambda: _js(drv, "return !!(window.GCRunPage && window.GCRunPage.state.loaded);"))


# what the browser logs as an error when a test asks for it: a refused start or
# setting (a 4xx), LabVision unreachable on a test hub, the QR library's CDN offline
EXPECTED_REFUSALS = ("cdn.jsdelivr.net", "/api/labvision/", "/draft/start", "/chemstation/settings")


def _page_errors(drv):
    return [e for e in _errors(drv) if not any(x in e for x in EXPECTED_REFUSALS)]


def _text(drv, testid):
    return _js(drv, "const e = document.querySelector('[data-testid=\"' + arguments[0] + '\"]');"
                    "return e ? e.textContent.trim() : null;", testid)


def _unlock(drv, pw):
    """The shell's masked dialog, when it asks (once per page and 15 minutes)."""
    if _wait(lambda: _js(drv, "return document.getElementById('admin-dialog').open;"), timeout=4):
        drv.find_element("id", "admin-password").send_keys(pw)
        _js(drv, "document.getElementById('admin-ok').click();")


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run-ui")
    demo = run_ui_demo.build(tmp)
    with booted(tmp) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        try:
            browser_sign_in(drv, port)
            yield drv, port, demo, pw
        finally:
            drv.quit()


def test_run_page_idle_running_and_qc_only(hub):
    from selenium.webdriver import ActionChains
    drv, port, demo, pw = hub

    # ── idle: GC-1's live state, New sequence, Run setup · N of 10 ────────
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    assert _js(drv, "return document.getElementById('run-idle').hidden;") is False
    assert _js(drv, "return document.getElementById('run-grid').hidden;") is True
    assert _text(drv, "state-pill") == "No sequence running"
    assert "ChemStation STANDBY · method SIMDISB.M" in _text(drv, "gc-state")
    assert _text(drv, "new-sequence") == "New sequence"
    assert _wait(lambda: _text(drv, "run-setup-link").startswith("Run setup · "))
    assert _text(drv, "run-setup-link").endswith(" of 10")
    assert _js(drv, "return document.querySelector('.nav-item[data-nav=instruments]').getAttribute('aria-current');") == "page"

    # ── running: GC-2, layout C ───────────────────────────────────────────
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)

    def vial(n):
        return _js(drv, "const v = document.querySelector('#tray [data-vial=\"' + arguments[0] + '\"]');"
                        "return [v.dataset.state, v.className];", n)
    assert _js(drv, "return document.getElementById('run-idle').hidden;") is True
    assert _js(drv, "return document.querySelectorAll('#tray .vial').length;") == 100
    assert vial(9)[0] == "running" and vial(3)[0] == "done" and vial(10)[0] == "waiting" and vial(40)[0] == "empty"
    assert "k-blank" in vial(1)[1] and "k-qc" in vial(2)[1]
    assert _text(drv, "state-pill") == "Running vial 9"
    assert _text(drv, "running-pill") == "Running 26-1189 · vial 9"
    assert _js(drv, "return document.getElementById('eta-small').textContent;") == "9 of 40 runs · 31 left"
    assert _js(drv, "return document.querySelectorAll('#timeline .tl-blk').length;") == 40
    assert _text(drv, "timeline-caption").startswith("now ")
    assert _js(drv, "return document.querySelectorAll('#run-rows tr').length;") == 40
    assert _js(drv, "return document.querySelector('#run-rows tr.now td:nth-child(4)').textContent;") == "26-1189"
    # the gate in a sentence, with its way out (control is off on a test hub)
    assert _text(drv, "run-gate").startswith("Remote control is off for GC-2")
    assert _js(drv, "return document.querySelector('#gate-way a').getAttribute('href');") == "/instruments/gc2/run-setup"
    # pointing at a run lights its vial and its block
    qc12 = demo.runs["gc2"][11]
    row12 = drv.find_element("css selector", f'#run-rows tr[data-run="{qc12}"]')
    ActionChains(drv).move_to_element(row12).perform()
    assert _wait(lambda: "hl" in vial(2)[1])
    assert _js(drv, "return document.querySelector('#timeline [data-run=\"' + arguments[0] + '\"]').classList.contains('hl');", qc12)
    # a waiting run can be removed; Abort waits for phase 0 (abort_supported false)
    assert _js(drv, "return !!document.querySelector('#run-rows tr[data-run=\"' + arguments[0] + '\"] [data-action=remove]');",
               demo.runs["gc2"][20])
    assert _js(drv, "return document.querySelector('[data-testid=abort]').disabled;") is True
    # Pause after this run -> Paused, the gate says who and why; Resume -> running again; one unlock
    click_when_ready(drv, "[data-testid=pause]")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "state-pill") == "Paused", timeout=30)
    assert _text(drv, "run-gate").startswith("Paused by Test Operator")
    click_when_ready(drv, "[data-testid=resume]")
    assert _wait(lambda: _text(drv, "state-pill") == "Running vial 9", timeout=30)
    assert not _js(drv, "return document.getElementById('admin-dialog').open;")

    # ── QC only: GC-3 ──────────────────────────────────────────────────────
    _open(drv, port, "/instruments/gc3/run")
    assert _run_ready(drv)
    assert _js(drv, "return document.getElementById('qc-only-pill').hidden;") is False
    assert _js(drv, "return document.getElementById('qcb-title').textContent;") == \
        "AF26 failed (90% cut): GC-3 is QC only until someone ends it"
    assert "The 9 samples run between the last good QC" in _js(drv, "return document.getElementById('qcb-text').textContent;")
    assert _js(drv, "return Array.from(document.querySelectorAll('#qcb-rows tr.out td:first-child'))"
                    ".map(t => t.textContent);") == ["90%"]
    assert _js(drv, "return document.querySelectorAll('#qc-stages .stg').length;") == 3
    assert _text(drv, "end-text") == "Every QC in the last batch has to pass: 2 of 3 so far. Ending it is logged with your name."
    assert _js(drv, "return document.getElementById('end-resume').disabled && document.getElementById('end-stay').disabled;")
    assert _js(drv, "return document.querySelectorAll('#cal-rows tr').length;") == 2
    hrefs = _js(drv, "return Array.from(document.querySelectorAll('#cal-rows a')).map(a => a.getAttribute('href'));")
    assert hrefs == [f"/calibration?instrument=gc3&sample={demo.samples['gc3-cal1']}",
                     f"/calibration?instrument=gc3&sample={demo.samples['gc3-cal2']}"]
    assert _js(drv, "return document.querySelectorAll('#batch-rows tr').length;") == 3
    assert _js(drv, "return document.querySelector('#batch-rows tr:nth-child(1) td:nth-child(3)').textContent;") == \
        "passed · 90% 334.8"
    assert _js(drv, "return document.getElementById('before-title').textContent;") == "The 9 samples before the failed QC"
    assert _text(drv, "requeue-all") == "Put all 9 back in the queue"
    assert [vial(n)[0] for n in range(3, 12)] == ["before-fail"] * 9
    assert vial(2)[0] == "running" and vial(12)[0] == "qc-only-wait"
    # "Choose…" lists the nine; Cancel leaves everything as it was
    click_when_ready(drv, "[data-testid=requeue-pick]")
    assert _wait(lambda: _js(drv, "return document.getElementById('pick-dialog').open;"))
    assert _js(drv, "return document.querySelectorAll('#pick-list input[type=checkbox]').length;") == 9
    _js(drv, "document.getElementById('pick-cancel').click();")
    assert _wait(lambda: not _js(drv, "return document.getElementById('pick-dialog').open;"))
    _shot(drv, "run-qc-only.png")
    assert _errors(drv) == []


def test_lease_banner_and_offline_marks(hub):
    """D17 on the page, from a sequence view carrying a lease (the page's own
    model: lane H shows `lease` only while the GC PC is silent and its lease
    has not expired, which a booted test hub cannot hold still)."""
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    ids = demo.runs["gc2"]
    _js(drv, """
        const st = window.GCRunPage.state;
        st.view.lease = {through_run_id: arguments[0], through_vial: 2, run_ids: arguments[1], expires_at: null};
        st.view.runs.find(r => r.id === arguments[2]).offline = true;
        window.GCRunPage.render();""", ids[11], ids[9:12], ids[5])
    assert _text(drv, "lease-banner") == "GC-2 can't reach the hub. It may run on its own up to vial 2 (AF26), then waits."
    marks = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=run-mark]')).map(m => m.textContent);")
    assert marks.count("may run on its own") == 3 and marks.count("ran while the hub was unreachable") == 1
    sel = '#run-rows tr[data-run="' + str(ids[10]) + '"]'
    assert _js(drv, "return document.querySelector(arguments[0] + ' [data-action=remove]').disabled;", sel) is True
    assert _js(drv, "return document.querySelector(arguments[0] + ' .grip').disabled;", sel) is True
    assert "ran while the hub was unreachable" in _js(
        drv, "return document.querySelector('#timeline [data-run=\"' + arguments[0] + '\"]').title;", ids[5])
```

- [ ] **Step 2: Run it and see it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q`
Expected: FAIL both tests at `assert _run_ready(drv)`: lane H's page route renders `run.html`, which does not exist yet, so the page is an error page and `window.GCRunPage` is undefined.

- [ ] **Step 3: Write the template.** Create `templates/run.html`:

```html
{% extends "_layout.html" %}
{#- v9 lane U: a GC's run page (spec §13, §16; layout C: the tray over a
    timeline, the run list beside). static/js/run_page.js draws it from
    /api/instruments/<id>/{sequences,qc,chemstation,run-setup} and
    /api/sequences/<id>, worded by lane J's GCRunView. The builder is a sheet
    over it (Task U5). Text only; no inline script. -#}
{% block title %}{{ instrument_name or instrument_id }} · Run{% endblock %}
{% block head %}<link rel="stylesheet" href="{{ url_for('static', filename='css/gc_pages.css') }}?v=4">
<link rel="stylesheet" href="{{ url_for('static', filename='css/run.css') }}?v=1">{% endblock %}
{% block topbar %}
  <nav class="crumbs" aria-label="Breadcrumb">
    <a href="/instruments">Instruments</a><span class="sep ico ico-chev" aria-hidden="true"></span>
    <a id="crumb-inst" href="/instruments/{{ instrument_id|urlencode }}">{{ instrument_name or instrument_id }}</a><span class="sep ico ico-chev" aria-hidden="true"></span>
    <b>Run</b>
  </nav>
  <span class="spacer"></span>
  <a class="btn btn-ghost btn-sm" id="setup-link" data-testid="run-setup-link" href="/instruments/{{ instrument_id|urlencode }}/run-setup">Run setup</a>
{% endblock %}
{% block content %}
<main class="content run" id="main" data-testid="run-page" data-instrument="{{ instrument_id }}" data-name="{{ instrument_name or instrument_id }}">
  <header class="card run-bar" data-testid="run-bar">
    <b class="run-gc" id="run-gc">{{ instrument_name or instrument_id }}</b>
    <span class="pill" id="state-pill" data-testid="state-pill">Loading…</span>
    <span class="pill error" id="qc-only-pill" data-testid="qc-only-pill" hidden>QC only</span>
    <span class="pill run" id="running-pill" data-testid="running-pill" hidden></span>
    <span class="spacer"></span>
    <div class="run-eta" data-testid="run-eta"><div class="big" id="eta-big"></div><div class="sm" id="eta-small"></div></div>
    <div class="run-actions" id="run-actions" data-testid="run-actions"></div>
  </header>

  <div class="run-note" id="lease-note" data-testid="lease-banner" data-tone="warn" role="status" hidden>
    <span class="glyph held" aria-hidden="true"></span><span class="note-text" id="lease-text"></span>
  </div>
  <div class="run-note" id="gate-note" data-testid="run-gate" role="status" aria-live="polite" hidden>
    <span class="glyph" id="gate-glyph" aria-hidden="true"></span><span class="note-text" id="gate-text"></span><span id="gate-way"></span>
  </div>

  <section class="qc-banner" id="qc-banner" data-testid="qc-banner" role="alert" hidden>
    <span class="ic" aria-hidden="true">!</span>
    <div class="qb-body">
      <h2 id="qcb-title"></h2>
      <p id="qcb-text"></p>
      <table class="tbl cuts-tbl" id="qcb-cuts" data-testid="qc-cuts" hidden>
        <thead><tr><th scope="col" id="qcb-head"></th><th scope="col">Result</th><th scope="col">Limits (LEM)</th></tr></thead>
        <tbody id="qcb-rows"></tbody>
      </table>
    </div>
  </section>

  <section class="card run-idle" id="run-idle" data-testid="run-idle" aria-labelledby="idle-title" hidden>
    <h2 id="idle-title">No sequence running</h2>
    <p class="state" data-testid="gc-state"><span class="glyph never" id="idle-glyph" aria-hidden="true"></span><span id="idle-text">Checking…</span></p>
    <div class="row" id="idle-actions" data-testid="idle-actions"></div>
    <ul class="history" id="idle-history" data-testid="idle-history"></ul>
  </section>

  <div class="run-grid" id="run-grid" hidden>
    <div class="run-left" id="run-left">
      <section class="card run-rack" aria-labelledby="rack-cap">
        <h2 class="cap" id="rack-cap">Tray</h2>
        <div class="rack-wrap">
          <ol class="tray" id="tray" data-testid="tray" aria-label="The tray, vial by vial"></ol>
          <div><ul class="legend" id="legend" data-testid="tray-legend"></ul><p class="rack-note" id="rack-note"></p></div>
        </div>
      </section>
      <section class="card run-tl" aria-labelledby="tl-cap">
        <h2 class="cap" id="tl-cap">Timeline</h2>
        <ol class="tl-track" id="timeline" data-testid="timeline" aria-label="The runs in order"></ol>
        <p class="tl-caption" id="tl-caption" data-testid="timeline-caption"></p>
      </section>
    </div>
    <div class="run-right">
      <section class="card qc-card" id="qc-card" data-testid="qc-card" aria-labelledby="qc-title" hidden>
        <h2 id="qc-title">Get {{ instrument_name or instrument_id }} back to green</h2>
        <ol class="stages" id="qc-stages" data-testid="qc-stages"></ol>
        <div class="qsec">
          <h3>1 · Calibrate</h3>
          <p class="caption">Run the CAL standard, assign its peaks, save when you're happy. Do it as many times as you need.</p>
          <div class="tablewrap"><table class="tbl att" data-testid="cal-runs">
            <thead><tr><th scope="col">Run</th><th scope="col">Time</th><th scope="col">Peaks</th><th scope="col"><span class="visually-hidden">Open</span></th></tr></thead>
            <tbody id="cal-rows"></tbody></table></div>
          <div class="row"><button type="button" class="btn btn-sm" id="run-cal" data-testid="run-calibration">Run calibration</button>
            <label class="check"><input type="checkbox" id="cal-blank" checked> Blank first</label>
            <span class="caption" id="cal-note"></span></div>
        </div>
        <div class="qsec">
          <h3>2 · QC</h3>
          <div class="row"><span id="qc-run-label">Run the QC</span>
            <span class="stepper" role="group" aria-label="How many QC runs">
              <button type="button" id="qc-minus" aria-label="One fewer">−</button><output id="qc-count" aria-live="polite">3</output><button type="button" id="qc-plus" aria-label="One more">+</button>
            </span><span>times</span>
            <button type="button" class="btn btn-primary btn-sm" id="run-qc" data-testid="run-qc">Run 3 QCs</button></div>
          <div class="tablewrap"><table class="tbl att" data-testid="qc-batch">
            <thead><tr><th scope="col">Run</th><th scope="col">Time</th><th scope="col">Result</th></tr></thead>
            <tbody id="batch-rows"></tbody></table></div>
          <p class="caption" id="batch-note"></p>
        </div>
        <div class="qsec">
          <h3>3 · End QC only</h3>
          <p class="caption" id="end-text" data-testid="end-text"></p>
          <div class="row"><button type="button" class="btn btn-sm" id="end-resume" data-testid="end-resume">End QC only and resume</button>
            <button type="button" class="btn btn-sm" id="end-stay" data-testid="end-stay">End QC only, stay paused</button></div>
        </div>
        <div class="qsec">
          <div class="row"><span class="caption">Also:</span>
            <button type="button" class="btn btn-ghost btn-sm" id="add-blank" data-testid="add-blank">Add a blank</button>
            <button type="button" class="btn btn-ghost btn-sm" id="add-test" data-testid="add-test">Add a test run…</button></div>
          <p class="card-msg" id="qc-msg" data-testid="qc-msg" role="status"></p>
        </div>
      </section>

      <section class="card before-card" id="before-card" data-testid="before-card" aria-labelledby="before-title" hidden>
        <h2 id="before-title"></h2>
        <p class="caption" id="before-text"></p>
        <div class="row"><button type="button" class="btn btn-sm" id="requeue-all" data-testid="requeue-all"></button>
          <button type="button" class="btn btn-sm" id="requeue-pick" data-testid="requeue-pick">Choose…</button></div>
      </section>

      <section class="card run-list" id="run-list" aria-labelledby="list-cap" hidden>
        <div class="list-head"><h2 class="cap" id="list-cap">Run order</h2><span class="caption" id="list-count"></span>
          <span class="spacer"></span><button type="button" class="btn btn-sm" id="add-runs" data-testid="add-runs" hidden>Add runs…</button></div>
        <p class="card-msg err" id="list-msg" data-testid="list-msg" role="alert" hidden></p>
        <div class="list-scroll" id="list-scroll">
          <table class="tbl runs-tbl" data-testid="run-list">
            <thead><tr><th scope="col"><span class="visually-hidden">Move</span></th><th scope="col">#</th><th scope="col">Vial</th><th scope="col">Name</th>
              <th scope="col">Kind</th><th scope="col">Status</th><th scope="col"><span class="visually-hidden">Actions</span></th></tr></thead>
            <tbody id="run-rows"></tbody>
          </table>
        </div>
      </section>
    </div>
  </div>
</main>

<dialog class="sheet" id="pick-dialog" data-testid="pick-dialog" aria-labelledby="pick-title">
  <form method="dialog" class="form" id="pick-form">
    <h2 id="pick-title">Put back in the queue</h2>
    <p>The samples that ran before the failed QC. The ones you tick go back after the QC-only runs and wait there until QC only ends.</p>
    <ul class="pick-list" id="pick-list"></ul>
    <div class="actions"><button type="button" class="btn" id="pick-cancel">Cancel</button>
      <button type="submit" class="btn btn-primary" id="pick-ok" data-testid="pick-ok">Put back</button></div>
  </form>
</dialog>
{% include "_confirm_dialog.html" %}
{% endblock %}
{% block scripts %}
<script src="{{ url_for('static', filename='js/sequence_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_setup_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_view.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/confirm_dialog.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_page.js') }}?v=1"></script>
{% endblock %}
```

- [ ] **Step 4: Write the page's script.** Create `static/js/run_page.js`:

```js
/* run_page.js (v9 lane U): a GC's run page (spec §13, §16; layout C).

   Reads GET /api/instruments/<iid>/{sequences, qc, chemstation, run-setup}
   and /api/sequences/<active id>; every word comes from lane J's GCRunView
   and GCRunSetupLogic (their adapters are the only readers of field names).
   Every change is an admin POST through GCShell.adminPost (the page's one
   GCAdminUnlock); a refusal is shown where the person acted (the list's or
   the card's line), in GCRunView.refusalText's words. Live: an update whose
   `instruments` names this GC, whose `kinds` names sequence or qc, or a
   reset, reloads in the background; times re-render every 15 s and a full
   reload runs every 60 s as a safety net. Every string is set with
   textContent. window.GCRunPage = {state, render, reload} for the smoke test. */
(function () {
    'use strict';
    const S = window.GCShell;
    const U = window.GCUi;
    const SL = window.GCSequenceLogic;
    const RV = window.GCRunView;
    const RS = window.GCRunSetupLogic;
    const C = window.GCConfirm;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const MAIN = $('main');
    const IID = MAIN.dataset.instrument;
    const BASE = '/api/instruments/' + enc(IID);
    const ADMIN = '/api/admin/instruments/' + enc(IID);
    const SETUP_HREF = '/instruments/' + enc(IID) + '/run-setup';
    let NAME = MAIN.dataset.name || IID;

    const st = { seqs: null, view: null, draftId: null, qc: null, cs: null, setup: null, loaded: false };
    let qcCount = 3;
    let hlVial = null;
    let hlRun = null;
    let listScrolled = false;
    let pendingList = false;
    let recentAdded = false;
    let dragId = null;

    const now = () => Date.now() + (st.view ? st.view.skewMs : 0);
    const seqState = () => (st.view && st.view.sequence ? st.view.sequence.state : null);
    const qcOnly = () => !!(st.qc && st.qc.qcOnly);
    function settings() {
        return Object.assign({}, SL.SETTINGS_DEFAULTS, (st.setup && st.setup.settings) || {}, (st.view && st.view.rack) || {});
    }
    function cycle() { return st.view ? RV.cycleFromEta(st.view.eta, st.view.runs, now()) : SL.DEFAULT_CYCLE_MIN; }

    // ── load ────────────────────────────────────────────────────────────────
    async function load(background) {
        const bg = background === true;
        const [seqs, qc, cs, setup] = await Promise.all([
            S.getJSON(BASE + '/sequences', bg), S.getJSON(BASE + '/qc', bg),
            S.getJSON(BASE + '/chemstation', bg), S.getJSON(BASE + '/run-setup', bg)]);
        const readAt = Date.now();
        if (seqs.status !== 200 || !seqs.body) {
            showProblem((seqs.body && seqs.body.error) || ('The hub answered HTTP ' + seqs.status + '.'));
            return;
        }
        st.seqs = seqs.body;
        st.draftId = Number.isInteger(seqs.body.draft_id) ? seqs.body.draft_id : null;
        st.qc = qc.status === 200 ? RV.fromQcView(qc.body) : null;
        st.cs = cs.status === 200 ? RV.fromChemstation(cs.body, readAt) : null;
        st.setup = setup.status === 200 ? RS.fromChecklist(setup.body, readAt) : null;
        const active = Number.isInteger(seqs.body.active_id) ? seqs.body.active_id : null;
        st.view = null;
        if (active !== null) {
            const v = await S.getJSON('/api/sequences/' + active, bg);
            if (v.status === 200) {
                st.view = RV.fromSequenceView(v.body, Date.now());
                if (st.view.instrumentName) NAME = st.view.instrumentName;
            }
        }
        st.loaded = true;
        render();
    }

    function showProblem(text) {
        const g = $('gate-note');
        g.hidden = false;
        g.dataset.tone = 'bad';
        $('gate-glyph').className = 'glyph error';
        $('gate-text').textContent = text;
        $('gate-way').replaceChildren(h('button', { type: 'button', className: 'btn btn-sm', text: 'Try again', onclick: () => load(false) }));
    }

    // ── render ──────────────────────────────────────────────────────────────
    function render() {
        document.title = NAME + ' · Run · GC Hub';
        $('run-gc').textContent = NAME;
        $('crumb-inst').textContent = NAME;
        $('qc-title').textContent = 'Get ' + NAME + ' back to green';
        $('setup-link').textContent = RS.navText(st.setup);
        renderBar();
        renderNotes();
        renderBanner();
        renderIdle();
        renderGrid();
        renderQcCard();
        renderBefore();
        if (!recentAdded) { S.addRecent({ href: location.pathname, label: NAME + ' · Run' }); recentAdded = true; }
    }

    function renderBar() {
        const pill = RV.statePill(st.view);
        const sp = $('state-pill');
        sp.textContent = pill.text;
        sp.className = 'pill' + (pill.tone ? ' ' + pill.tone : '');
        $('qc-only-pill').hidden = !qcOnly();
        const rp = st.view ? RV.runningPill(st.view.runs) : null;
        $('running-pill').hidden = !rp;
        $('running-pill').textContent = rp || '';
        const eta = RV.etaText(st.view, now());
        $('eta-big').textContent = eta.big;
        $('eta-small').textContent = eta.small;
        renderActions();
    }

    function renderActions() {
        const s = seqState();
        const out = [];
        if (st.view && (s === 'running' || s === 'starting')) {
            out.push(h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'pause', text: 'Pause after this run', onclick: pause }));
        }
        if (st.view && s === 'paused') {
            out.push(h('button', { type: 'button', className: 'btn btn-primary btn-sm', 'data-testid': 'resume', text: 'Resume', onclick: resume }));
        }
        if (st.view && RV.isActive(s)) {
            out.push(h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'cancel', text: 'Cancel…', onclick: cancelSeq }));
            const flying = st.view.runs.some(r => RV.IN_FLIGHT.includes(r.state));
            const can = flying && !!(st.cs && st.cs.abortSupported);
            out.push(h('button', { type: 'button', className: 'btn btn-sm btn-danger', 'data-testid': 'abort', text: 'Abort…', disabled: !can,
                                   title: !flying ? 'Nothing is injecting.' : (can ? 'Stop the run injecting now'
                                       : "Abort isn't confirmed on this ChemStation yet (phase 0)."), onclick: abortRun }));
        }
        if (!qcOnly()) {
            out.push(h('button', { type: 'button', className: 'btn btn-ghost btn-sm', 'data-testid': 'start-qc-only', text: 'QC only…', onclick: startQcOnly }));
        }
        $('run-actions').replaceChildren(...out);
    }

    function wayOut(action) {
        if (action === 'setup') return [h('a', { className: 'btn btn-sm', href: SETUP_HREF, text: 'Open run setup' })];
        if (action === 'resume') return [h('button', { type: 'button', className: 'btn btn-sm', text: 'Resume', onclick: resume })];
        if (action === 'resolve') return [h('button', { type: 'button', className: 'btn btn-sm', text: 'Show the run', onclick: showGateRun })];
        if (action === 'qc-only') return [h('button', { type: 'button', className: 'btn btn-sm', text: 'What to do', onclick: () => $('qc-card').scrollIntoView({ block: 'start' }) })];
        return [];
    }

    function renderNotes() {
        const lease = st.view ? st.view.lease : null;
        $('lease-note').hidden = !lease;
        $('lease-text').textContent = lease ? RV.leaseText(lease, st.view.runs, NAME) : '';
        const note = $('gate-note');
        if (!st.view || !st.view.gate) { note.hidden = true; return; }
        // a paused sequence shows who paused it and why, with Resume, whatever else holds
        const gate = seqState() === 'paused' ? { decision: 'hold', reason: 'paused' } : st.view.gate;
        const s = RV.gateSentence(gate, { gcName: NAME, runs: st.view.runs, sequence: st.view.sequence, nowMs: now() });
        note.hidden = !s.text;
        note.dataset.tone = s.tone === 'info' ? '' : s.tone;
        $('gate-glyph').className = 'glyph ' + (s.tone === 'bad' ? 'error' : (s.tone === 'warn' ? 'held' : 'working'));
        $('gate-text').textContent = s.text;
        $('gate-way').replaceChildren(...wayOut(s.action));
    }

    function showGateRun() {
        const v = st.view;
        const id = v && v.gate && v.gate.run_id !== null && v.gate.run_id !== undefined ? v.gate.run_id
            : ((v && v.runs.find(r => RV.NEEDS_PERSON.includes(r.state) && !r.resolution)) || {}).id;
        const row = id === undefined ? null : $('run-rows').querySelector('tr[data-run="' + id + '"]');
        if (!row) return;
        row.scrollIntoView({ block: 'center' });
        const b = row.querySelector('button[data-action]:not([disabled])');
        if (b) b.focus();
    }

    function renderBanner() {
        const b = RV.bannerView(st.qc, { gcName: NAME });
        $('qc-banner').hidden = !b;
        if (!b) return;
        $('qcb-title').textContent = b.title;
        $('qcb-text').textContent = b.body;
        $('qcb-cuts').hidden = !b.cuts.length;
        $('qcb-head').textContent = b.cutsHead;
        $('qcb-rows').replaceChildren(...b.cuts.map(c => h('tr', { className: c.ok ? null : 'out' },
            h('td', { text: c.test }), h('td', { text: c.value }), h('td', { text: c.limits }))));
    }

    function renderIdle() {
        const idle = !st.view;
        $('run-idle').hidden = !idle;
        if (!idle) return;
        const gs = RV.gcStateText(st.cs, now(), st.setup ? st.setup.settings : null);
        $('idle-glyph').className = 'glyph ' + ({ error: 'error', held: 'held', final: 'final' }[gs.tone] || 'never');
        $('idle-text').textContent = gs.text;
        const draft = st.draftId !== null;
        $('idle-title').textContent = draft ? 'A draft is waiting' : 'No sequence running';
        const acts = [h('button', { type: 'button', className: 'btn btn-primary', 'data-testid': 'new-sequence',
                                    text: draft ? 'Open the draft' : 'New sequence', onclick: openBuilder })];
        if (draft) acts.push(h('button', { type: 'button', className: 'btn btn-ghost btn-danger', 'data-testid': 'discard-draft', text: 'Discard the draft', onclick: discardDraft }));
        if (st.setup && !st.setup.controlEnabled) {
            acts.push(h('span', { className: 'caption' }, 'Remote control is off for ' + NAME + ': build a sequence now, and ',
                h('a', { className: 'link', href: SETUP_HREF, text: 'finish run setup' }), ' to start it.'));
        }
        $('idle-actions').replaceChildren(...acts);
        const past = ((st.seqs && st.seqs.sequences) || []).filter(q => q.state === 'finished' || q.state === 'cancelled').slice(0, 5);
        $('idle-history').replaceChildren(...past.map(q => h('li', { text: 'Sequence ' + q.id + ' · ' + q.state +
            (q.ended_at ? ' ' + SL.whenText(Date.parse(q.ended_at), now()) : '') + (q.created_by ? ' · built by ' + U.actorName(q.created_by) : '') })));
    }

    function renderGrid() {
        const v = st.view;
        $('run-grid').hidden = !v && !qcOnly();
        $('run-grid').classList.toggle('solo', !v);
        $('run-left').hidden = !v;
        $('run-list').hidden = !v;
        if (!v) return;
        renderTray();
        renderTimeline();
        renderList();
    }

    function kindClass(kind) { return kind === 'blank' || kind === 'qc' || kind === 'cal' ? ' k-' + kind : ''; }

    function renderTray() {
        const s = settings();
        const cells = RV.vialStates(st.view.runs, s, { qcOnly: qcOnly() });
        $('rack-cap').textContent = 'Tray · ' + s.tray_size + ' vials · ' + cells.filter(c => c.state !== 'empty').length + ' loaded';
        $('tray').replaceChildren(...cells.map(c => h('li', {
            className: 'vial' + kindClass(c.kind) + (hlVial === c.vial ? ' hl' : ''), 'data-vial': c.vial, 'data-state': c.state,
            title: c.title, 'aria-label': c.title, text: String(c.vial) })));
        if (!$('legend').childElementCount) {
            $('legend').replaceChildren(...RV.LEGEND.map(l => h('li', {},
                h('span', { className: 'vial' + kindClass(l.kind), 'data-state': l.state, 'aria-hidden': 'true' }), h('span', { text: l.label }))));
        }
        $('rack-note').textContent = 'Blank, QC and CAL use ' + NAME + "'s saved vials (" + s.blank_vial + ', ' + s.qc_vial + ', ' +
            s.cal_vial + '). Point at a run to find its vial.';
    }

    function renderTimeline() {
        const v = st.view;
        const blocks = RV.timelineBlocks(v.runs, { nowMs: now(), cycleMin: cycle(), qcOnly: qcOnly(),
                                                   onHold: !!(v.eta && v.eta.on_hold), lease: v.lease });
        $('timeline').replaceChildren(...blocks.map(b => h('li', {
            className: 'tl-blk' + (b.kind === 'qc' ? ' k-qc' : '') + (hlRun === b.id ? ' hl' : ''), 'data-run': b.id, 'data-state': b.state,
            'data-leased': b.leased ? 'true' : null, title: b.title, 'aria-label': b.title, text: b.label })));
        $('tl-caption').textContent = RV.timelineCaption(blocks, v.eta, now());
    }

    function listBusy() {
        const a = document.activeElement;
        return !!(a && a !== document.body && $('run-rows').contains(a));
    }

    function renderList() {
        const v = st.view;
        if (listBusy()) { pendingList = true; return; }
        pendingList = false;
        const s = seqState();
        const onHold = !!(v.eta && v.eta.on_hold);
        const starts = RV.plannedStarts(v.runs, { nowMs: now(), cycleMin: cycle(), onHold, qcOnly: qcOnly() });
        const ctx = { nowMs: now(), starts, cycleMin: cycle(), qcOnly: qcOnly(), gate: v.gate, lease: v.lease };
        const actx = { seqState: s, gate: v.gate, lease: v.lease };
        $('list-count').textContent = RV.progressText(v.runs);
        $('add-runs').hidden = !RV.isActive(s);
        $('run-rows').replaceChildren(...v.runs.filter(r => r.state !== 'removed').map(r => runRow(r, ctx, actx)));
        if (!listScrolled) {
            const cur = $('run-rows').querySelector('tr.now');
            const box = $('list-scroll');
            if (cur) box.scrollTop = Math.max(0, cur.offsetTop - box.clientHeight / 2);
            listScrolled = true;
        }
    }

    function runRow(r, ctx, actx) {
        const stt = RV.runStatus(r, ctx);
        const mv = RV.canMove(r, actx);
        const acts = RV.runActions(r, actx);
        const waiting = r.state === 'waiting' && RV.isActive(actx.seqState);
        return h('tr', { 'data-run': r.id, 'data-vial': r.vial === null || r.vial === undefined ? null : r.vial,
                         'data-testid': 'run-row', className: RV.IN_FLIGHT.includes(r.state) ? 'now' : null },
            h('td', {}, waiting ? h('button', { type: 'button', className: 'grip', 'data-move': r.id, draggable: mv.ok ? 'true' : null,
                                                disabled: !mv.ok, 'aria-label': 'Move run ' + r.position + ' (arrow keys)',
                                                title: mv.ok ? 'Drag, or use the arrow keys, to move it' : mv.why, text: '⋮⋮' }) : null),
            h('td', { className: 'm', text: String(r.position) }),
            h('td', { text: r.vial === null || r.vial === undefined ? '—' : String(r.vial) }),
            h('td', { className: 'name', text: r.name }),
            h('td', { className: 'm', text: RV.kindLabel(r.kind) }),
            h('td', {}, h('span', { className: stt.tone ? 'st-' + stt.tone : null, text: stt.text }),
                stt.marks.length ? h('span', { className: 'marks' }, ...stt.marks.map(m => h('span', { className: 'mark', 'data-testid': 'run-mark', text: m }))) : null),
            h('td', {}, h('span', { className: 'row-actions' }, ...acts.map(a => h('button', {
                type: 'button', className: 'btn btn-sm' + (a.action === 'remove' || a.action === 'treat-as-failed' ? ' btn-ghost' : ''),
                'data-action': a.action, 'data-run': r.id, text: a.label, disabled: a.disabled ? true : null, title: a.why || null,
                onclick: () => runAction(r, a) })))));
    }

    // ── QC only: the card and the samples before the failed QC ──────────────
    function renderQcCard() {
        const on = qcOnly();
        $('qc-card').hidden = !on;
        if (!on) return;
        const q = st.qc;
        const s = settings();
        const stages = RV.stagesView(q);
        const items = [];
        stages.forEach((g, i) => {
            items.push(h('li', { className: 'stg', 'data-state': g.state }, g.n + ' · ' + g.label,
                g.note ? h('span', { className: 'note', text: ' (' + g.note + ')' }) : null));
            if (i < stages.length - 1) items.push(h('li', { className: 'caption', 'aria-hidden': 'true', text: '→' }));
        });
        $('qc-stages').replaceChildren(...items);
        const cal = RV.calRowsView(q, { iid: IID, gcName: NAME, nowMs: now() });
        $('cal-rows').replaceChildren(...(cal.length ? cal.map(c => h('tr', { className: c.current ? 'current' : null },
            h('td', { text: c.label }), h('td', { text: c.time }), h('td', { text: c.peaks }),
            h('td', {}, c.href ? h('a', { className: 'link', href: c.href, text: 'Open' }) : null)))
            : [h('tr', {}, h('td', { colspan: 4, className: 'caption', text: 'No calibration run yet. It is optional.' }))]));
        $('cal-note').textContent = 'CAL is vial ' + s.cal_vial + (s.cal_name ? ' (' + s.cal_name + ')' : '') + ' · ~' + Math.round(cycle()) + ' min';
        $('qc-run-label').textContent = 'Run ' + (q.qcName || 'the QC');
        renderCount();
        const rows = RV.batchRowsView(q, { qcName: q.qcName, nowMs: now(), cycleMin: cycle(), focusTest: RV.focusTest(q) });
        $('batch-rows').replaceChildren(...(rows.length ? rows.map(r => h('tr', { className: r.tone === 'run' ? 'now' : null },
            h('td', { text: r.label }), h('td', { text: r.time }), h('td', { className: r.tone ? 'st-' + r.tone : null, text: r.result })))
            : [h('tr', {}, h('td', { colspan: 3, className: 'caption', text: 'No QC batch yet.' }))]));
        const calNow = q.calibration && q.calibration.saved_at ? ' the calibration saved at ' + SL.clock12(Date.parse(q.calibration.saved_at)) + ' and'
            : ' ' + NAME + "'s calibration and";
        $('batch-note').replaceChildren('Results use' + calNow + ' ' + NAME + "'s current correction factors (",
            h('a', { className: 'link', href: '/instruments/' + enc(IID) + '#corrections', text: 'change' }), ').');
        const end = RV.endView(q);
        $('end-text').textContent = end.text;
        $('end-resume').disabled = !end.ok;
        $('end-stay').disabled = !end.ok;
        const active = !!st.view && RV.isActive(seqState());
        for (const id of ['add-blank', 'add-test']) {
            $(id).disabled = !active;
            $(id).title = active ? 'It runs at the front, before the waiting runs.' : 'Run calibration or QC first: that starts a QC-only sequence.';
        }
    }

    function renderCount() {
        $('qc-count').textContent = String(qcCount);
        $('qc-minus').disabled = qcCount <= 1;
        $('qc-plus').disabled = qcCount >= 10;
        $('run-qc').textContent = 'Run ' + qcCount + ' QC' + (qcCount === 1 ? '' : 's');
    }

    function renderBefore() {
        const b = qcOnly() ? RV.beforeView(st.qc) : null;
        $('before-card').hidden = !b;
        if (!b) return;
        $('before-title').textContent = b.title;
        $('before-text').textContent = b.text;
        $('requeue-all').hidden = !b.count;
        $('requeue-all').textContent = b.count === 1 ? 'Put it back in the queue' : 'Put all ' + b.count + ' back in the queue';
        $('requeue-pick').hidden = b.count < 2;
    }

    // ── changes (admin) ─────────────────────────────────────────────────────
    function say(id) {
        return (text) => {
            const el = $(id);
            el.textContent = text;
            el.hidden = !text;
            el.classList.toggle('err', !!text);
        };
    }
    const listMsg = say('list-msg');
    const qcMsg = say('qc-msg');

    async function post(path, body, okText, where) {
        if (where) where('');
        const r = await S.adminPost(path, body || {}, { quiet: true });
        if (!r || r.status === 403) return null;
        if (r.status === 200) {
            if (okText) S.toast(okText);
            reloadSoon(0);
            return r.body || {};
        }
        const msg = r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'));
        if (where) where(msg); else S.toast(msg, 'err');
        return null;
    }

    const seqPath = () => '/api/admin/sequences/' + st.view.sequence.id;
    function pause() { return post(seqPath() + '/pause', {}, 'Pausing: the run in progress finishes, the next vial waits.'); }
    function resume() { return post(seqPath() + '/resume', {}, 'Resumed.'); }

    async function cancelSeq() {
        const a = await C.ask({ title: 'Cancel this sequence?', danger: true, typed: NAME, ok: 'Cancel the sequence',
                                text: 'Nothing more starts on ' + NAME + '. The run in progress finishes. This is logged with your name.' });
        if (a) await post(seqPath() + '/cancel', { confirm: a.typed }, 'Sequence cancelled.');
    }

    async function abortRun() {
        const a = await C.ask({ title: 'Abort the run in progress?', danger: true, typed: NAME, ok: 'Abort the run',
                                text: 'ChemStation stops the run injecting now on ' + NAME + '; its result is lost. Pause first if you only want the next vial to wait.' });
        if (a) await post(ADMIN + '/chemstation/abort', { confirm: a.typed }, 'Abort sent to the GC PC.');
    }

    async function startQcOnly() {
        const a = await C.ask({ title: 'Turn on QC only?', input: 'Why', inputRequired: true, ok: 'Turn on QC only',
                                text: 'Only blanks, CAL, QC and test runs may start on ' + NAME + '; customer samples wait until someone ends it.' });
        if (a) await post(ADMIN + '/qc-only/start', { reason: a.input }, NAME + ' is QC only.');
    }

    async function endQcOnly(resumeAfter) {
        const a = await C.ask({ title: resumeAfter ? 'End QC only and resume?' : 'End QC only and stay paused?',
                                ok: resumeAfter ? 'End and resume' : 'End, stay paused',
                                text: (resumeAfter ? 'Customer samples start again on ' + NAME + '.' : 'Customer samples may run again once you resume.') +
                                      ' This is logged with your name.' });
        if (a) await post(ADMIN + '/qc-only/end', { resume: resumeAfter }, 'QC only ended.', qcMsg);
    }

    async function discardDraft() {
        const a = await C.ask({ title: 'Discard the draft?', danger: true, ok: 'Discard', text: 'Its runs are deleted. Nothing has run.' });
        if (a) await post(ADMIN + '/draft/discard', {}, 'Draft discarded.');
    }

    const RESOLVED = { retry: 'Sent back to the front of the queue.', skip: 'Skipped.', ran: 'Marked as run.',
                       'rerun-qc': 'A new QC run is at the front.', 'treat-as-failed': 'Treated as failed: QC only is on.' };

    async function runAction(r, a) {
        if (a.disabled) return;
        if (a.action === 'remove') {
            const ok = await C.ask({ title: 'Remove run ' + r.position + '?', ok: 'Remove',
                                     text: r.name + ' (vial ' + r.vial + ') will not run. The vial stays in the tray; vials never move once a sequence starts.' });
            if (ok) await post(seqPath() + '/runs', { remove: [r.id] }, 'Removed.', listMsg);
            return;
        }
        if (a.confirm) {
            const ok = await C.ask({ title: 'Treat this QC as failed?', danger: true, ok: 'Treat as failed',
                                     text: NAME + ' becomes QC only: customer samples wait until someone ends it. A QC is never passed by hand.' });
            if (!ok) return;
        }
        await post(seqPath() + '/runs/' + r.id + '/resolve', { action: a.action }, RESOLVED[a.action], listMsg);
    }

    function waitingIds() {
        return st.view.runs.filter(r => r.state === 'waiting').sort((x, y) => x.position - y.position).map(r => r.id);
    }

    function moveTo(id, targetId) {
        const ids = waitingIds();
        const from = ids.indexOf(id);
        const to = ids.indexOf(targetId);
        if (from < 0 || to < 0 || from === to) return null;
        ids.splice(to, 0, ids.splice(from, 1)[0]);
        return post(seqPath() + '/runs', { move: ids }, 'Moved.', listMsg);
    }

    function openPick() {
        const list = (st.qc && st.qc.samplesBefore) || [];
        $('pick-list').replaceChildren(...list.map(sb => h('li', {}, h('label', {},
            h('input', { type: 'checkbox', value: String(sb.sample_id), checked: true }),
            h('span', { text: String(sb.lab_id || sb.sample_id) + (sb.injection_dt ? ' · injected ' + SL.hubClock(sb.injection_dt) : '') })))));
        $('pick-dialog').showModal();
    }

    function openBuilder(mode) {
        if (!window.GCBuilder) { S.toast('The sequence builder did not load: reload the page.', 'err'); return; }
        const s = settings();
        window.GCBuilder.open({
            mode: mode === 'add' ? 'add' : 'draft', iid: IID, gcName: NAME, draftId: st.draftId,
            seqId: st.view && st.view.sequence ? st.view.sequence.id : null,
            used: st.view ? st.view.runs.filter(r => r.state !== 'removed' && Number.isInteger(r.vial)).map(r => r.vial) : [],
            settings: s, qcName: st.qc ? st.qc.qcName : null, calName: s.cal_name || null,
            gcState: RV.gcStateText(st.cs, now(), st.setup ? st.setup.settings : null),
            cycleMin: cycle(), onDone: () => reloadSoon(0),
        });
    }

    // ── highlight: a run row lights its vial and its block ──────────────────
    function highlight(vial, runId) {
        if (vial === hlVial && runId === hlRun) return;
        hlVial = vial;
        hlRun = runId;
        document.querySelectorAll('#tray .vial.hl, #timeline .tl-blk.hl').forEach(e => e.classList.remove('hl'));
        if (vial !== null) { const v = $('tray').querySelector('[data-vial="' + vial + '"]'); if (v) v.classList.add('hl'); }
        if (runId !== null) { const b = $('timeline').querySelector('[data-run="' + runId + '"]'); if (b) b.classList.add('hl'); }
    }
    function rowHover(ev) {
        const tr = ev.target.closest('tr[data-run]');
        if (!tr) return;
        highlight(tr.dataset.vial ? +tr.dataset.vial : null, +tr.dataset.run);
    }

    // ── wiring ──────────────────────────────────────────────────────────────
    const rows = $('run-rows');
    rows.addEventListener('mouseover', rowHover);
    rows.addEventListener('focusin', rowHover);
    rows.addEventListener('mouseleave', () => highlight(null, null));
    rows.addEventListener('focusout', () => { setTimeout(() => { if (pendingList && !listBusy() && st.view) renderList(); }, 0); });
    rows.addEventListener('keydown', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g || g.disabled || (ev.key !== 'ArrowUp' && ev.key !== 'ArrowDown')) return;
        ev.preventDefault();
        const id = +g.dataset.move;
        const ids = waitingIds();
        const j = ids.indexOf(id) + (ev.key === 'ArrowUp' ? -1 : 1);
        if (j >= 0 && j < ids.length) moveTo(id, ids[j]);
    });
    rows.addEventListener('dragstart', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g || g.disabled) { ev.preventDefault(); return; }
        dragId = +g.dataset.move;
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', String(dragId));
        g.closest('tr').classList.add('dragging');
    });
    rows.addEventListener('dragover', (ev) => {
        const tr = ev.target.closest('tr[data-run]');
        if (dragId === null || !tr || !waitingIds().includes(+tr.dataset.run)) return;
        ev.preventDefault();
        rows.querySelectorAll('tr.drop-above').forEach(x => x.classList.remove('drop-above'));
        tr.classList.add('drop-above');
    });
    rows.addEventListener('drop', (ev) => {
        const tr = ev.target.closest('tr[data-run]');
        if (dragId === null || !tr) return;
        ev.preventDefault();
        const from = dragId;
        dragId = null;
        moveTo(from, +tr.dataset.run);
    });
    rows.addEventListener('dragend', () => {
        dragId = null;
        rows.querySelectorAll('tr.dragging, tr.drop-above').forEach(x => x.classList.remove('dragging', 'drop-above'));
    });

    $('qc-minus').addEventListener('click', () => { qcCount = Math.max(1, qcCount - 1); renderCount(); });
    $('qc-plus').addEventListener('click', () => { qcCount = Math.min(10, qcCount + 1); renderCount(); });
    $('run-cal').addEventListener('click', () => post(ADMIN + '/qc-only/run-calibration', { blank_first: $('cal-blank').checked },
        'Calibration run added at the front.', qcMsg));
    $('run-qc').addEventListener('click', () => post(ADMIN + '/qc-only/run-qc', { count: qcCount },
        qcCount + ' QC run' + (qcCount === 1 ? '' : 's') + ' added at the front.', qcMsg));
    $('end-resume').addEventListener('click', () => endQcOnly(true));
    $('end-stay').addEventListener('click', () => endQcOnly(false));
    $('add-blank').addEventListener('click', () => post(seqPath() + '/runs',
        { insert: { rows: [{ name: 'Blank', kind: 'blank', vial: null }], front: true } }, 'A blank is at the front.', qcMsg));
    $('add-test').addEventListener('click', async () => {
        const a = await C.ask({ title: 'Add a test run', input: 'Name (sent to ChemStation)', inputRequired: true, ok: 'Add',
                                text: 'It runs at the front, before the waiting runs. Letters, digits, spaces, _ - . only; at most 40.' });
        if (a) await post(seqPath() + '/runs', { insert: { rows: [{ name: a.input, kind: 'test', vial: null }], front: true } },
            'The test run is at the front.', qcMsg);
    });
    $('requeue-all').addEventListener('click', () => post(ADMIN + '/qc-only/requeue', { sample_ids: null },
        'Put back in the queue, after the QC-only runs.', qcMsg));
    $('requeue-pick').addEventListener('click', openPick);
    $('pick-cancel').addEventListener('click', () => $('pick-dialog').close());
    $('pick-form').addEventListener('submit', (ev) => {
        ev.preventDefault();
        const ids = Array.from($('pick-list').querySelectorAll('input:checked')).map(i => +i.value);
        $('pick-dialog').close();
        if (ids.length) post(ADMIN + '/qc-only/requeue', { sample_ids: ids }, ids.length + ' put back in the queue.', qcMsg);
    });
    $('add-runs').addEventListener('click', () => openBuilder('add'));

    S.onInstruments((body) => {
        const inst = ((body && body.instruments) || []).find(i => i.id === IID);
        if (inst && inst.name && inst.name !== NAME && !(st.view && st.view.instrumentName)) { NAME = inst.name; if (st.loaded) render(); }
    });

    let reloadTimer = null;
    function reloadSoon(ms) {
        clearTimeout(reloadTimer);
        reloadTimer = setTimeout(() => load(true), ms === undefined ? 300 : ms);
    }
    function onLive(u) {
        if (u.reset || (u.instruments || []).includes(IID) || (u.kinds || []).some(k => k === 'sequence' || k === 'qc')) reloadSoon();
    }
    if (window.GCLiveAdapter) window.GCLiveAdapter.subscribe(onLive);
    setInterval(() => {
        if (!st.loaded) return;
        renderBar();
        renderNotes();
        renderIdle();
        if (st.view) { renderTimeline(); renderList(); }
        renderQcCard();
    }, 15000);
    setInterval(() => load(true), 60000);
    load(false);

    window.GCRunPage = { state: st, render, reload: () => load(false), openBuilder };
})();
```

- [ ] **Step 5: Hold the new script to the static rules.** In `tests/test_ui_v31_static.py`, add `"run_page.js"` to the end of the `JS` list (after `"confirm_dialog.js"`) and `"run.html"` to the end of `TEMPLATES` (after `"_confirm_dialog.html"`).

- [ ] **Step 6: Run the tests.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_ui_v31_static.py -q`
Expected: passed (both run-page tests; the static rules).

- [ ] **Step 7: Commit.**

```bash
git add templates/run.html static/js/run_page.js tests/test_ui_run_smoke.py tests/test_ui_v31_static.py
git commit -m "v9 U: the run page (tray over timeline, run list, gate sentence, QC-only card, lease)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U5: The sequence builder (a sheet over the run page)

**Files:** Create `static/js/sequence_builder.js`; Modify `templates/run.html`, `tests/test_ui_run_smoke.py`, `tests/test_ui_v31_static.py`.

- [ ] **Step 1: Write the failing Selenium test.** Append to `tests/test_ui_run_smoke.py`:

```python
def _brows(drv):
    """The builder's rows: [vial shown, name, kind]."""
    return _js(drv, "return Array.from(document.querySelectorAll('#b-rows tr[data-i]')).map(t => "
                    "[t.querySelector('input.vial-in').value, t.querySelector('.lab').textContent, t.querySelector('select').value]);")


def _vial_input(drv, i):
    return drv.find_element("css selector", f'#b-rows input.vial-in[data-v="{i}"]')


def _type_vial(drv, i, text):
    """Type a vial into row i the way a person's edit ends: one change event
    (WebDriver's clear() fires its own change, which re-renders the rows)."""
    _js(drv, "const el = document.querySelector('#b-rows input.vial-in[data-v=\"' + arguments[0] + '\"]');"
             "el.focus(); el.value = arguments[1]; el.dispatchEvent(new Event('change', {bubbles: true}));", i, text)


def test_builder_scan_paste_csv_pin_clash_insert_save(hub, tmp_path):
    from selenium.webdriver import ActionChains
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    # D9: a Blank and the QC sample first (GC-1's LEM names no QC sample: "QC")
    assert _wait(lambda: _brows(drv) == [["1", "Blank", "blank"], ["2", "QC", "qc"]])
    assert _wait(lambda: _js(drv, "return document.getElementById('b-method').value;") == "SIMDISB.M")
    assert _text(drv, "builder-saved") == "Not saved to the hub yet"

    # the scan box: Enter adds one; commas and semicolons split; a paste with line breaks adds each
    scan = drv.find_element("id", "b-scan")
    scan.send_keys("26-1183", Keys.ENTER)
    scan.send_keys("26-1184, 26-1185;26-1186", Keys.ENTER)
    _js(drv, "const dt = new DataTransfer(); dt.setData('text/plain', '26-1187\\n26-1188\\n');"
             "document.getElementById('b-scan').dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));")
    assert _wait(lambda: [r[1] for r in _brows(drv)] ==
                 ["Blank", "QC", "26-1183", "26-1184", "26-1185", "26-1186", "26-1187", "26-1188"])
    assert [r[0] for r in _brows(drv)] == ["1", "2", "3", "4", "5", "6", "7", "8"]
    assert _text(drv, "builder-count") == "8 runs · vials follow the run order"
    assert _text(drv, "builder-done-at").startswith("8 runs · done ~") and _text(drv, "builder-done-at").endswith(" if started now")

    # pin a vial by typing it; the rows after it follow the run order around it
    _type_vial(drv, 5, "20")
    assert _wait(lambda: [r[0] for r in _brows(drv)] == ["1", "2", "3", "4", "5", "20", "6", "7"])
    assert "set" in _vial_input(drv, 5).get_attribute("class")
    assert _text(drv, "builder-count") == "8 runs · 1 vial pinned by hand"
    # pointing at the row lights its vial in the tray
    ActionChains(drv).move_to_element(drv.find_element("css selector", '#b-rows tr[data-i="5"] .lab')).perform()
    assert _wait(lambda: _js(drv, "return document.querySelector('#b-tray [data-vial=\"20\"]').classList.contains('hl');"))

    # two rows on one vial: both red, a note on each, the tray's vial red; start refuses
    _type_vial(drv, 7, "20")
    assert _wait(lambda: "clash" in _vial_input(drv, 7).get_attribute("class"))
    notes = _js(drv, "return Array.from(document.querySelectorAll('#b-rows .b-note.bad')).map(n => n.textContent);")
    assert notes == ["vial 20 is used twice", "vial 20 is used twice"]
    assert _js(drv, "return document.querySelector('#b-tray [data-vial=\"20\"]').dataset.state;") == "clash"
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: _text(drv, "builder-problems") == "Fix the vials marked in red first.")
    _type_vial(drv, 7, "")                                   # clearing a typed vial unpins it
    assert _wait(lambda: not _js(drv, "return !!document.querySelector('#b-rows input.clash');"))

    # "+" on row 3: new rows go below it, the marker says so; "Back to the end"
    click_when_ready(drv, '#b-rows [data-ins="2"]')
    assert _wait(lambda: _text(drv, "builder-where").startswith("New Lab IDs go after row 3."))
    assert _js(drv, "return document.querySelectorAll('#b-rows tr.marker').length;") == 1
    drv.find_element("id", "b-scan").send_keys("26-1190", Keys.ENTER)
    assert _wait(lambda: _brows(drv)[3][1] == "26-1190")
    assert _text(drv, "builder-where").startswith("New Lab IDs go after row 4.")
    click_when_ready(drv, "#b-where button")
    assert _wait(lambda: _text(drv, "builder-where") == "New Lab IDs go to the end of the run order.")

    # move a row with the keyboard (the grip): 26-1190 back above 26-1183
    grip = drv.find_element("css selector", '#b-rows [data-grip="3"]')
    grip.send_keys(Keys.ARROW_UP)
    assert _wait(lambda: [r[1] for r in _brows(drv)][2:4] == ["26-1190", "26-1183"])

    # a CSV with a header: Lab ID, Vial, Kind
    csv = tmp_path / "run list.csv"
    csv.write_text("Customer,Lab ID,Vial,Kind\nAcme,26-1201,,\nAcme,26-1202,,test\n", encoding="utf-8")
    _js(drv, "document.getElementById('b-csv').hidden = false;")
    drv.find_element("id", "b-csv").send_keys(str(csv))
    assert _wait(lambda: [r[1:] for r in _brows(drv)][-2:] == [["26-1201", "sample"], ["26-1202", "test"]])

    # LabVision: a drawer; unreachable on a test hub, so it says so (no dead end) and closes
    click_when_ready(drv, "[data-testid=builder-labvision]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('b-drawer').hidden;"))
    assert _wait(lambda: len(_text(drv, "labvision-list") or "") > 0)
    _js(drv, "document.getElementById('lv-close').click();")
    assert _wait(lambda: _js(drv, "return document.getElementById('b-drawer').hidden;"))

    # Save draft: the one unlock; the hub holds the same rows and the pinned vial
    click_when_ready(drv, "[data-testid=builder-save]")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "builder-saved") == "Saved to the hub", timeout=30)
    _, seqs = get(port, "/api/instruments/gc1/sequences")
    assert seqs["draft_id"] is not None
    _, draft = get(port, f"/api/sequences/{seqs['draft_id']}")
    names = [r["name"] for r in sorted(draft["runs"], key=lambda r: r["position"])]
    assert names == [r[1] for r in _brows(drv)]
    assert [r["vial"] for r in draft["runs"] if r["name"] == "26-1186"] == [20]

    # Check & start on a test hub: the hub refuses (remote control is off) and the builder says why
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: len(_text(drv, "builder-problems") or "") > 10, timeout=30)
    assert _js(drv, "return document.getElementById('builder').open;")

    # close: the page offers the draft; reopen: the same rows; discard: gone
    click_when_ready(drv, "[data-testid=builder-close]")
    assert _wait(lambda: _text(drv, "new-sequence") == "Open the draft", timeout=30)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: [r[1] for r in _brows(drv)] == names)
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: _text(drv, "new-sequence") == "New sequence", timeout=30)
    assert get(port, "/api/instruments/gc1/sequences")[1]["draft_id"] is None
    assert _page_errors(drv) == []


def test_add_runs_to_a_running_sequence_keeps_vials(hub):
    """While running, "Add runs…" opens the builder on the frozen tray: a new
    sample takes the lowest vial the sequence has not used."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=add-runs]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    assert _js(drv, "return document.getElementById('b-title').textContent;") == "GC-2 · Add runs to the sequence"
    assert _brows(drv) == []
    drv.find_element("id", "b-scan").send_keys("26-1300", Keys.ENTER)
    assert _wait(lambda: _brows(drv) == [["38", "26-1300", "sample"]])        # vials 1-37 are the sequence's
    assert _js(drv, "return document.querySelector('#b-tray [data-vial=\"5\"]').dataset.state;") == "loaded"
    _js(drv, "document.getElementById('b-place').value = 'end';")
    click_when_ready(drv, "[data-testid=builder-start]")
    _unlock(drv, pw)
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"), timeout=30)
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#run-rows tr').length;") == 41, timeout=30)
    _, v = get(port, f"/api/sequences/{demo.seq['gc2']}")
    added = [r for r in v["runs"] if r["name"] == "26-1300"]
    assert len(added) == 1 and added[0]["vial"] == 38 and added[0]["position"] == 41
```

- [ ] **Step 2: Run it and see it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q -k "builder or add_runs"`
Expected: FAIL both at `assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))`: there is no builder sheet yet (`run_page.js` toasts "The sequence builder did not load").

- [ ] **Step 3: Add the sheet to the run page.** In `templates/run.html`, insert this block right before the line `{% include "_confirm_dialog.html" %}`:

```html
<dialog class="sheet builder" id="builder" data-testid="builder" aria-labelledby="b-title">
  <div class="b-bar">
    <h2 id="b-title">New sequence</h2>
    <label><span class="visually-hidden">Method</span><select id="b-method" data-testid="builder-method"></select></label>
    <span class="caption" id="b-gc-state" data-testid="builder-gc-state"></span>
    <span class="spacer"></span>
    <div class="run-eta"><div class="big" id="b-dur" data-testid="builder-duration"></div><div class="sm" id="b-dur-small" data-testid="builder-done-at"></div></div>
    <label id="b-place-wrap" hidden><span class="visually-hidden">Where the new runs go</span>
      <select id="b-place" data-testid="builder-place"><option value="end">At the end</option><option value="front">Before the next waiting run</option></select></label>
    <button type="button" class="btn btn-primary" id="b-start" data-testid="builder-start">Check &amp; start</button>
    <button type="button" class="icon-btn" id="b-close" data-testid="builder-close" aria-label="Close the builder">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
  </div>
  <ul class="b-problems" id="b-problems" data-testid="builder-problems" role="alert" hidden></ul>
  <div class="b-body">
    <section class="b-panel" aria-label="Run order">
      <div class="b-tools">
        <label class="b-scan-wrap"><span class="visually-hidden">Scan, type or paste Lab IDs</span>
          <input type="text" class="b-scan" id="b-scan" data-testid="builder-scan" placeholder="Scan, type or paste Lab IDs, then Enter" autocomplete="off" spellcheck="false"></label>
        <button type="button" class="btn btn-sm" id="b-csv-btn" data-testid="builder-csv">Upload CSV</button>
        <input type="file" id="b-csv" data-testid="builder-csv-input" accept=".csv,.txt,text/csv,text/plain" hidden>
        <button type="button" class="btn btn-sm" id="b-lv-btn" data-testid="builder-labvision">From LabVision…</button>
      </div>
      <div class="b-where" id="b-where" data-testid="builder-where"></div>
      <div class="b-scroll">
        <table class="tbl b-tbl">
          <thead><tr><th scope="col"><span class="visually-hidden">Move</span></th><th scope="col">#</th><th scope="col">Vial</th><th scope="col">Lab ID</th>
            <th scope="col">Kind</th><th scope="col">Note</th><th scope="col" colspan="2"><span class="visually-hidden">Row actions</span></th></tr></thead>
          <tbody id="b-rows" data-testid="builder-rows"></tbody>
        </table>
      </div>
      <div class="b-foot"><span id="b-count" data-testid="builder-count"></span><span class="spacer"></span>
        <span id="b-saved" data-testid="builder-saved" role="status"></span>
        <button type="button" class="btn btn-ghost btn-sm" id="b-save" data-testid="builder-save">Save draft</button>
        <button type="button" class="btn btn-ghost btn-sm" id="b-clear" data-testid="builder-clear">Remove all samples</button>
        <button type="button" class="btn btn-ghost btn-sm btn-danger" id="b-discard" data-testid="builder-discard">Discard</button></div>
    </section>
    <aside class="b-side" aria-labelledby="b-tray-cap">
      <h3 class="cap" id="b-tray-cap">Tray</h3>
      <ol class="tray" id="b-tray" data-testid="builder-tray" aria-label="The tray as this sequence fills it"></ol>
      <ul class="legend" id="b-legend"></ul>
      <p class="b-help" id="b-help"></p>
    </aside>
    <aside class="b-drawer" id="b-drawer" data-testid="labvision-drawer" aria-labelledby="lv-title" hidden>
      <div class="lv-head"><h3 id="lv-title">From LabVision</h3>
        <input type="date" id="lv-date" data-testid="labvision-date" aria-label="The day the samples were logged">
        <button type="button" class="icon-btn" id="lv-close" aria-label="Close LabVision">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
        <p class="caption">Samples logged that day with a D2887 test. Ones already on this rack or already run are greyed out, with why.</p></div>
      <ul class="lv-list" id="lv-list" data-testid="labvision-list"></ul>
      <div class="lv-foot"><label class="check"><input type="checkbox" id="lv-all"> All</label><span class="spacer"></span>
        <button type="button" class="btn btn-sm" id="lv-cancel">Cancel</button>
        <button type="button" class="btn btn-primary btn-sm" id="lv-add" data-testid="labvision-add">Add</button></div>
    </aside>
  </div>
</dialog>
```

and in its `{% block scripts %}`, replace the line `<script src="{{ url_for('static', filename='js/run_page.js') }}?v=1"></script>` with:

```html
<script src="{{ url_for('static', filename='js/sequence_builder.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_page.js') }}?v=1"></script>
```

- [ ] **Step 4: Write the builder.** Create `static/js/sequence_builder.js`:

```js
/* sequence_builder.js (v9 lane U): the sequence builder, a sheet over the run
   page (spec §7, §16; the approved builder-v2 mockup): the run order and the
   scan box in one panel, Upload CSV, From LabVision (a drawer by date), vial
   cells (typing pins a vial; clearing unpins), + to add below a row, × to
   remove, drag or arrow keys on the grip to reorder, the tray beside (a row
   lights its vial), the duration and "done ~… if started now", Check & start,
   Save draft, Discard.

   Two modes: "draft" (the GC's one draft, saved on the server as it changes
   once the page is unlocked; until then "Not saved to the hub yet" and Save
   draft, with a copy in this tab's sessionStorage) and "add" (new runs for a
   started sequence: vials are frozen, so a new run takes a vial no run of the
   sequence has used). Rules are lane J's GCSequenceLogic; refusals are worded
   by GCRunView.refusalText. window.GCBuilder.open(opts):
     {mode, iid, gcName, draftId, seqId, used: [vials], settings, qcName,
      calName, gcState: {text, tone}, cycleMin, onDone(reason)}
   Every string is set with textContent. */
(function () {
    'use strict';
    const S = window.GCShell;
    const SL = window.GCSequenceLogic;
    const RV = window.GCRunView;
    const C = window.GCConfirm;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const STORE = 'gc.builder.';
    const KIND_OPTIONS = SL.RUN_KINDS.map(k => [k, RV.kindLabel(k)]);

    let o = null;
    let rows = [];
    let at = null;
    let method = null;
    let methods = [];
    let check = null;
    let cycleMin = null;
    let saved = 'local';
    let saveError = '';
    let problems = [];
    let hlVial = null;
    let saveTimer = null;
    let checkTimer = null;
    let checkSeq = 0;
    let dragFrom = null;
    let closing = false;

    const dlg = $('builder');
    if (!dlg) return;
    const ctx = () => ({ qcName: o.qcName, calName: o.calName });
    const draftMode = () => o && o.mode === 'draft';
    const assigned = () => (draftMode() ? SL.assignVials(rows, o.settings) : SL.insertVials(rows, o.used, o.settings));

    // ── this tab's copy of an unsaved draft (never a password) ──────────────
    function readCopy() {
        try {
            const v = JSON.parse(window.sessionStorage.getItem(STORE + o.iid) || 'null');
            if (!v || !Array.isArray(v.rows)) return null;
            const ok = v.rows.filter(r => r && typeof r.typed === 'string' && SL.RUN_KINDS.includes(r.kind))
                .map(r => ({ typed: r.typed, kind: r.kind, vial: SL.isVial(r.vial) ? r.vial : null }));
            return ok.length ? { rows: ok, method: typeof v.method === 'string' ? v.method : null } : null;
        } catch (_e) { return null; }
    }
    function writeCopy() {
        if (!draftMode()) return;
        try { window.sessionStorage.setItem(STORE + o.iid, JSON.stringify({ rows, method })); } catch (_e) { /* storage off */ }
    }
    function dropCopy() {
        try { window.sessionStorage.removeItem(STORE + o.iid); } catch (_e) { /* storage off */ }
    }

    // ── open / close ────────────────────────────────────────────────────────
    async function open(opts) {
        o = opts;
        rows = [];
        at = null;
        check = null;
        problems = [];
        saved = 'local';
        saveError = '';
        cycleMin = typeof opts.cycleMin === 'number' ? opts.cycleMin : null;
        method = (opts.settings && opts.settings.default_method) || null;
        $('b-title').textContent = opts.gcName + ' · ' + (draftMode() ? 'New sequence' : 'Add runs to the sequence');
        $('b-start').textContent = draftMode() ? 'Check & start' : 'Add runs';
        for (const id of ['b-save', 'b-discard', 'b-clear']) $(id).hidden = !draftMode();
        $('b-place-wrap').hidden = draftMode();
        $('b-gc-state').textContent = opts.gcState ? opts.gcState.text : '';
        $('b-drawer').hidden = true;
        const m = await S.getJSON('/api/instruments/' + enc(opts.iid) + '/chemstation/methods');
        methods = m.status === 200 && m.body && Array.isArray(m.body.methods) ? m.body.methods : [];
        if (draftMode()) {
            if (opts.draftId !== null && opts.draftId !== undefined) {
                const d = await S.getJSON('/api/sequences/' + opts.draftId);
                if (d.status === 200 && d.body) {
                    rows = SL.rowsFromRuns(d.body.runs);
                    method = (d.body.sequence && d.body.sequence.method) || method;
                    saved = 'saved';
                }
            }
            if (!rows.length) {
                const copy = readCopy();
                if (copy) { rows = copy.rows; method = copy.method || method; } else rows = SL.startRows(ctx());
            }
        }
        renderMethod();
        renderLegend();
        render();
        closing = false;
        if (!dlg.open) dlg.showModal();
        $('b-scan').focus();
        if (draftMode()) {
            if (saved !== 'saved') scheduleSave();
            scheduleCheck(0);
        }
    }

    function close() {
        closing = true;
        if (dlg.open) dlg.close();
    }

    // ── render ──────────────────────────────────────────────────────────────
    function renderMethod() {
        const sel = $('b-method');
        const list = methods.slice();
        if (method && !list.includes(method)) list.unshift(method);
        if (!list.length) {
            sel.replaceChildren(h('option', { value: '', text: "No methods from the GC PC yet" }));
            sel.disabled = true;
            return;
        }
        sel.disabled = !draftMode();
        sel.replaceChildren(...list.map(n => h('option', { value: n, text: n })));
        if (!method) method = list[0];
        sel.value = method;
    }

    function renderLegend() {
        const items = [['empty', 'Empty'], ['loaded', 'Sample / test'], ['blank', 'Blank'], ['qc', 'QC'], ['cal', 'CAL'], ['clash', 'Two runs, one vial']];
        $('b-legend').replaceChildren(...items.map(([state, label]) => h('li', {},
            h('span', { className: 'vial', 'data-state': state, 'aria-hidden': 'true' }), h('span', { text: label }))));
        const s = o.settings;
        $('b-help').textContent = (draftMode()
            ? 'CSV: one Lab ID per line, or columns Lab ID with optional Vial and Kind. '
            : 'Vials are frozen once a sequence starts: a new run takes a vial no run of it has used. ') +
            'Blank, QC and CAL use ' + o.gcName + "'s saved vials (" + s.blank_vial + ', ' + s.qc_vial + ', ' + s.cal_vial + ').';
    }

    function kindSelect(kind, i) {
        return h('select', { className: 'kind-sel', 'data-k': i, 'aria-label': 'Kind of row ' + (i + 1) },
            ...KIND_OPTIONS.map(([k, label]) => h('option', { value: k, text: label, selected: k === kind ? true : null })));
    }

    function markerRow(middle) {
        return h('tr', { className: 'marker' }, h('td', { colspan: 8 }, h('div', { className: 'marker-line' },
            h('span', { text: '▸ New rows go here' }),
            middle ? h('button', { type: 'button', 'data-end': '1', text: 'add at the end instead' }) : null)));
    }

    function rowEl(r, i, a, note) {
        const pinned = SL.isVial(r.vial);
        const bad = !!(a && a.problem);
        return h('tr', { 'data-i': i, 'data-vial': a && SL.isVial(a.vial) ? a.vial : null, 'data-testid': 'builder-row' },
            h('td', {}, h('button', { type: 'button', className: 'grip', 'data-grip': i, draggable: 'true',
                                      'aria-label': 'Move row ' + (i + 1) + ' (arrow keys)', title: 'Drag, or use the arrow keys, to move it', text: '⋮⋮' })),
            h('td', { className: 'num', text: String(i + 1) }),
            h('td', {}, h('input', { type: 'text', inputmode: 'numeric', 'data-v': i, 'data-testid': 'builder-vial',
                                     className: 'vial-in' + (pinned ? ' set' : '') + (bad ? ' clash' : ''),
                                     value: a && a.vial !== null && a.vial !== undefined ? String(a.vial) : '',
                                     'aria-label': 'Vial for row ' + (i + 1),
                                     title: pinned ? 'Pinned: clear it to follow the run order' : 'Follows the run order: type a number to pin it' })),
            h('td', { className: 'lab', text: SL.nameFor(r, ctx()) }),
            h('td', {}, kindSelect(r.kind, i)),
            h('td', { className: 'b-note' + (note.bad ? ' bad' : ''), text: note.text }),
            h('td', {}, h('button', { type: 'button', className: 'icon', 'data-ins': i, 'aria-label': 'Add below row ' + (i + 1), title: 'Add below this row', text: '+' })),
            h('td', {}, h('button', { type: 'button', className: 'icon', 'data-del': i, 'aria-label': 'Remove row ' + (i + 1), title: 'Remove', text: '×' })));
    }

    function render() {
        const a = assigned();
        const notes = SL.rowNotes(rows, a, o.settings, draftMode() ? check : null);
        const body = [];
        rows.forEach((r, i) => {
            if (at !== null && i === at) body.push(markerRow(true));
            body.push(rowEl(r, i, a[i], notes[i]));
        });
        if (at === null) body.push(markerRow(false));
        $('b-rows').replaceChildren(...body);
        const where = [h('span', { text: SL.markerText(at) })];
        if (at !== null) where.push(h('button', { type: 'button', 'data-end': '1', text: 'Back to the end' }));
        $('b-where').replaceChildren(...where);
        $('b-count').textContent = SL.countText(rows, o.settings);
        renderTray(a);
        renderDuration();
        renderProblems();
        renderSaved();
    }

    function renderTray(a) {
        const cells = SL.builderTray(rows, a, o.settings, ctx());
        const used = new Set(draftMode() ? [] : o.used);
        $('b-tray').replaceChildren(...cells.map(c => {
            const loadedBefore = c.state === 'empty' && used.has(c.vial);
            const state = loadedBefore ? 'loaded' : c.state;
            const title = loadedBefore ? 'Vial ' + c.vial + ': a run of this sequence' : c.title;
            return h('li', { className: 'vial' + (hlVial === c.vial ? ' hl' : ''), 'data-vial': c.vial, 'data-state': state,
                             title, 'aria-label': title, text: String(c.vial) });
        }));
    }

    function renderDuration() {
        const cyc = cycleMin !== null ? cycleMin : (check && typeof check.cycle_minutes === 'number' ? check.cycle_minutes : null);
        if (draftMode()) {
            const d = SL.buildDuration(rows.length, cyc, Date.now());
            $('b-dur').textContent = d.big;
            $('b-dur-small').textContent = d.small;
        } else {
            $('b-dur').textContent = rows.length ? SL.durationText(rows.length * SL.cycleOf(cyc)) : '';
            $('b-dur-small').textContent = rows.length + ' new run' + (rows.length === 1 ? '' : 's');
        }
    }

    function renderProblems() {
        const global = draftMode() && check && Array.isArray(check.errors)
            ? check.errors.filter(e => e && !Number.isInteger(e.row)).map(e => String(e.message)) : [];
        const all = problems.concat(global.filter(g => !problems.includes(g)));
        $('b-problems').hidden = !all.length;
        $('b-problems').replaceChildren(...all.map(p => h('li', { text: p })));
    }

    function renderSaved() {
        if (!draftMode()) { $('b-saved').textContent = ''; return; }
        const words = { saved: 'Saved to the hub', saving: 'Saving…', local: 'Not saved to the hub yet',
                        error: 'Not saved: ' + saveError };
        $('b-saved').textContent = words[saved] || '';
        $('b-save').hidden = saved === 'saved' || saved === 'saving';
    }

    function highlight(vial) {
        if (vial === hlVial) return;
        hlVial = vial;
        $('b-tray').querySelectorAll('.vial.hl').forEach(v => v.classList.remove('hl'));
        if (vial !== null) { const v = $('b-tray').querySelector('[data-vial="' + vial + '"]'); if (v) v.classList.add('hl'); }
    }

    // ── changes ─────────────────────────────────────────────────────────────
    function changed() {
        problems = [];
        writeCopy();
        render();
        scheduleSave();
        scheduleCheck();
    }

    function addRows(newRows, what) {
        if (!newRows.length) return;
        if (rows.length + newRows.length > SL.MAX_RUNS) {
            problems = ['A sequence holds at most ' + SL.MAX_RUNS + ' runs: nothing was added.'];
            render();
            return;
        }
        const next = SL.addRows(rows, newRows, at);
        rows = next.rows;
        at = next.at;
        S.toast(what || ('Added ' + newRows.length + ' run' + (newRows.length === 1 ? '' : 's') + '.'));
        changed();
    }

    function addNames(names) {
        addRows(names.map(n => ({ typed: n, kind: 'sample', vial: null })));
    }

    function scheduleSave() {
        if (!draftMode()) return;
        saved = 'local';
        renderSaved();
        clearTimeout(saveTimer);
        saveTimer = setTimeout(() => {
            const unlocked = window.GCAdminUnlock && window.GCAdminUnlock.page && window.GCAdminUnlock.page.get();
            if (unlocked) saveDraft();
        }, 800);
    }

    async function saveDraft() {
        clearTimeout(saveTimer);
        saved = 'saving';
        renderSaved();
        const r = await S.adminPost('/api/admin/instruments/' + enc(o.iid) + '/draft',
                                    { runs: SL.draftRuns(rows, ctx()), method: method || null }, { quiet: true });
        if (!r || r.status === 403) { saved = 'local'; renderSaved(); return false; }
        if (r.status === 200) {
            saved = 'saved';
            if (r.body && r.body.sequence && Number.isInteger(r.body.sequence.id)) o.draftId = r.body.sequence.id;
            dropCopy();
            renderSaved();
            return true;
        }
        saved = 'error';
        saveError = r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('the hub answered HTTP ' + r.status));
        renderSaved();
        return false;
    }

    function scheduleCheck(ms) {
        if (!draftMode()) return;
        clearTimeout(checkTimer);
        checkTimer = setTimeout(runCheck, ms === undefined ? 500 : ms);
    }

    async function runCheck() {
        const mine = ++checkSeq;
        try {
            const r = await fetch('/api/sequences/check', {
                method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(SL.checkBody(o.iid, rows, method, ctx())) });
            const res = await window.GCSession.readJson(r);
            if (mine !== checkSeq || !o) return;
            check = res.status === 200 && res.body ? res.body : null;
            if (!check && res.body && res.body.error) problems = [String(res.body.error)];
        } catch (_e) {
            if (mine !== checkSeq) return;
            check = null;
        }
        render();
    }

    async function startSequence() {
        problems = [];
        const local = SL.canStart(rows, assigned(), method, null);
        if (!local.ok) { problems = [local.why]; render(); return; }
        clearTimeout(checkTimer);
        await runCheck();
        const c = SL.canStart(rows, assigned(), method, check);
        if (!c.ok) { problems = [c.why]; render(); return; }
        if (saved !== 'saved' && !(await saveDraft())) {
            if (saved === 'error') { problems = ['Not saved: ' + saveError]; render(); }
            return;
        }
        const r = await S.adminPost('/api/admin/instruments/' + enc(o.iid) + '/draft/start', {}, { quiet: true });
        if (!r || r.status === 403) return;
        if (r.status === 200) {
            dropCopy();
            S.toast('Started: ' + o.gcName + "'s PC asks for the first vial within a minute.");
            close();
            return;
        }
        problems = [r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'))];
        render();
    }

    async function addToSequence() {
        problems = [];
        const a = assigned();
        if (!rows.length) { problems = ['Add at least one run.']; render(); return; }
        if (a.some(x => x.problem)) { problems = ['Fix the vials marked in red first.']; render(); return; }
        const blank = rows.findIndex(r => (r.kind === 'sample' || r.kind === 'test') && !String(r.typed || '').trim());
        if (blank >= 0) { problems = ['Row ' + (blank + 1) + ' has no name.']; render(); return; }
        const r = await S.adminPost('/api/admin/sequences/' + o.seqId + '/runs',
            { insert: { rows: SL.draftRuns(rows, ctx()), front: $('b-place').value === 'front' } }, { quiet: true });
        if (!r || r.status === 403) return;
        if (r.status === 200) {
            S.toast(rows.length + ' run' + (rows.length === 1 ? '' : 's') + ' added.');
            close();
            return;
        }
        problems = [r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'))];
        render();
    }

    async function discard() {
        const a = await C.ask({ title: 'Discard this draft?', danger: true, ok: 'Discard', text: 'Its runs are deleted. Nothing has run.' });
        if (!a) return;
        dropCopy();
        if (o.draftId !== null && o.draftId !== undefined) {
            const r = await S.adminPost('/api/admin/instruments/' + enc(o.iid) + '/draft/discard', {}, { quiet: true });
            if (!r || r.status === 403) return;
            if (r.status !== 200 && r.status !== 404) {
                problems = [(r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.')];
                render();
                return;
            }
        }
        S.toast('Draft discarded.');
        close();
    }

    // ── LabVision by date ───────────────────────────────────────────────────
    function today() {
        const t = window.GCLive && window.GCLive.serverToday && window.GCLive.serverToday();
        if (t) return t;
        const d = new Date();
        return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }

    async function loadLabVision() {
        const list = $('lv-list');
        list.replaceChildren(h('li', { className: 'empty', text: 'Asking LabVision…' }));
        const r = await S.getJSON('/api/labvision/samples?date=' + enc($('lv-date').value || today()));
        const body = r.body || {};
        if (r.status !== 200 || body.error) {
            list.replaceChildren(h('li', { className: 'empty', text: body.error ? String(body.error)
                : "LabVision didn't answer (HTTP " + r.status + '). Scan or paste the Lab IDs instead.' }));
            return;
        }
        const items = SL.labvisionItems(body.samples, rows);
        if (!items.length) { list.replaceChildren(h('li', { className: 'empty', text: 'No D2887 samples were logged that day.' })); return; }
        list.replaceChildren(...items.map(it => h('li', {}, h('label', { className: it.off ? 'off' : null },
            h('input', { type: 'checkbox', 'data-lv': it.lab_id, disabled: it.off ? true : null }),
            h('span', {}, h('b', { text: it.lab_id }), it.customer ? ' · ' + it.customer : '',
                h('span', { className: 'sub', text: (it.logged ? 'logged ' + it.logged : '') + (it.off ? (it.logged ? ' · ' : '') + it.off : '') }))))));
    }

    function openLabVision() {
        if (!$('lv-date').value) $('lv-date').value = today();
        $('lv-all').checked = false;
        $('b-drawer').hidden = false;
        loadLabVision();
        $('lv-date').focus();
    }

    // ── wiring ──────────────────────────────────────────────────────────────
    const scan = $('b-scan');
    scan.addEventListener('keydown', (ev) => {
        if (ev.key !== 'Enter') return;
        ev.preventDefault();
        const names = SL.splitPaste(scan.value);
        scan.value = '';
        addNames(names);
    });
    scan.addEventListener('paste', (ev) => {
        const text = (ev.clipboardData && ev.clipboardData.getData('text/plain')) || '';
        if (!/[\r\n,;\t]/.test(text)) return;
        ev.preventDefault();
        addNames(SL.splitPaste(text));
    });

    $('b-csv-btn').addEventListener('click', () => $('b-csv').click());
    $('b-csv').addEventListener('change', () => {
        const input = $('b-csv');
        const file = input.files && input.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
            const parsed = SL.parseCsv(String(reader.result || ''));
            if (parsed.rows.length > SL.MAX_RUNS) {
                problems = ['Nothing added from ' + file.name + ': ' + parsed.errors[parsed.errors.length - 1]];
                render();
            } else {
                addRows(parsed.rows.map(r => ({ typed: r.name, kind: r.kind || 'sample', vial: r.vial })),
                        'CSV ' + file.name + ': ' + parsed.rows.length + ' row' + (parsed.rows.length === 1 ? '' : 's') + ' added.');
                if (parsed.errors.length) { problems = parsed.errors.map(e => file.name + ': ' + e); render(); }
            }
            input.value = '';
        };
        reader.readAsText(file);
    });

    $('b-lv-btn').addEventListener('click', openLabVision);
    $('lv-date').addEventListener('change', loadLabVision);
    for (const id of ['lv-close', 'lv-cancel']) $(id).addEventListener('click', () => { $('b-drawer').hidden = true; $('b-lv-btn').focus(); });
    $('lv-all').addEventListener('change', () => {
        $('lv-list').querySelectorAll('input[data-lv]:not([disabled])').forEach(b => { b.checked = $('lv-all').checked; });
    });
    $('lv-add').addEventListener('click', () => {
        const pick = Array.from($('lv-list').querySelectorAll('input[data-lv]:checked')).map(b => b.dataset.lv);
        $('b-drawer').hidden = true;
        addNames(pick);
    });

    const tbody = $('b-rows');
    tbody.addEventListener('click', (ev) => {
        const t = ev.target.closest('button');
        if (!t) return;
        if (t.dataset.del !== undefined) {
            const next = SL.removeRow(rows, +t.dataset.del, at);
            rows = next.rows;
            at = next.at;
            changed();
        } else if (t.dataset.ins !== undefined) {
            at = SL.insertBelow(+t.dataset.ins, rows.length);
            render();
            scan.focus();
        } else if (t.dataset.end !== undefined) {
            at = null;
            render();
        }
    });
    $('b-where').addEventListener('click', (ev) => { if (ev.target.closest('button[data-end]')) { at = null; render(); } });
    tbody.addEventListener('change', (ev) => {
        const t = ev.target;
        if (t.dataset.v !== undefined) {
            const i = +t.dataset.v;
            const p = SL.parseVialInput(t.value, o.settings.tray_size);
            if (p.error) { problems = ['Row ' + (i + 1) + ': ' + p.error]; render(); return; }
            rows[i] = Object.assign({}, rows[i], { vial: p.vial });
            changed();
        } else if (t.dataset.k !== undefined) {
            const i = +t.dataset.k;
            rows[i] = Object.assign({}, rows[i], { kind: t.value });
            changed();
        }
    });
    tbody.addEventListener('mouseover', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (tr) highlight(tr.dataset.vial ? +tr.dataset.vial : null);
    });
    tbody.addEventListener('mouseleave', () => highlight(null));
    tbody.addEventListener('focusin', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (tr) highlight(tr.dataset.vial ? +tr.dataset.vial : null);
        if (ev.target.classList && ev.target.classList.contains('vial-in')) ev.target.select();
    });
    tbody.addEventListener('keydown', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g || (ev.key !== 'ArrowUp' && ev.key !== 'ArrowDown')) return;
        ev.preventDefault();
        const from = +g.dataset.grip;
        const to = from + (ev.key === 'ArrowUp' ? -1 : 1);
        if (to < 0 || to >= rows.length) return;
        const next = SL.moveRow(rows, from, to, at);
        rows = next.rows;
        at = next.at;
        changed();
        const moved = tbody.querySelector('[data-grip="' + to + '"]');
        if (moved) moved.focus();
    });
    tbody.addEventListener('dragstart', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g) { ev.preventDefault(); return; }
        dragFrom = +g.dataset.grip;
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', String(dragFrom));
        g.closest('tr').classList.add('dragging');
    });
    tbody.addEventListener('dragover', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (dragFrom === null || !tr) return;
        ev.preventDefault();
        tbody.querySelectorAll('tr.drop-above').forEach(x => x.classList.remove('drop-above'));
        tr.classList.add('drop-above');
    });
    tbody.addEventListener('drop', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (dragFrom === null || !tr) return;
        ev.preventDefault();
        const next = SL.moveRow(rows, dragFrom, +tr.dataset.i, at);
        dragFrom = null;
        rows = next.rows;
        at = next.at;
        changed();
    });
    tbody.addEventListener('dragend', () => { dragFrom = null; render(); });

    $('b-method').addEventListener('change', () => { method = $('b-method').value || null; changed(); });
    $('b-clear').addEventListener('click', () => { rows = rows.filter(r => r.kind !== 'sample'); at = null; changed(); });
    $('b-save').addEventListener('click', () => saveDraft());
    $('b-start').addEventListener('click', () => (draftMode() ? startSequence() : addToSequence()));
    $('b-discard').addEventListener('click', discard);
    $('b-close').addEventListener('click', close);
    dlg.addEventListener('close', () => {
        clearTimeout(saveTimer);
        clearTimeout(checkTimer);
        const done = o && o.onDone;
        if (done) done(closing ? 'closed' : 'escape');
    });

    window.GCBuilder = { open, close };
})();
```

- [ ] **Step 5: Hold it to the static rules.** In `tests/test_ui_v31_static.py`, add `"sequence_builder.js"` to the end of the `JS` list.

- [ ] **Step 6: Run the tests.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_ui_v31_static.py -q`
Expected: passed (the builder tests, the run-page tests from U4, the static rules).

- [ ] **Step 7: Commit.**

```bash
git add templates/run.html static/js/sequence_builder.js tests/test_ui_run_smoke.py tests/test_ui_v31_static.py
git commit -m "v9 U: the sequence builder (scan, paste, CSV, LabVision, pin, clash, insert point, drag, save, start)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U6: The run setup page (`run_setup.html`, `run_setup_page.js`)

**Files:** Create `templates/run_setup.html`, `static/js/run_setup_page.js`; Modify `tests/test_ui_run_smoke.py`, `tests/test_ui_v31_static.py`.

- [ ] **Step 1: Write the failing Selenium test.** Append to `tests/test_ui_run_smoke.py`:

```python
def _item(drv, n, script):
    return _js(drv, "const li = document.querySelector('li[data-item=\"' + arguments[0] + '\"]'); " + script, n)


def test_run_setup_page_checklist_settings_ticks_trial_switch(hub):
    import re
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run-setup")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-item]').length;") == 10)
    assert re.match(r"^\d+ of 10 done · next: \S", _text(drv, "setup-summary"))
    assert re.match(r"^\d+ of 10$", _text(drv, "setup-count"))
    assert _text(drv, "control-pill") == "Remote control locked"
    titles = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=setup-item] h3')).map(h => h.textContent);")
    assert [t.split(" · ")[0] for t in titles] == [str(n) for n in range(1, 11)]
    assert titles[6] == "7 · Watch a week of runs"
    # exactly one item is "current", and it is the first one not done and not blocked
    states = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=setup-item]')).map(li => li.dataset.state);")
    assert states.count("current") == 1
    assert states.index("current") == next(i for i, s in enumerate(states) if s not in ("done", "blocked"))
    # item 4: the GC's saved settings, the methods the GC PC reported
    assert _js(drv, "return document.getElementById('rs-cal_name').value;") == "D2887 Cal Std"
    assert _js(drv, "return document.getElementById('rs-default_method').value;") == "SIMDISB.M"
    assert _js(drv, "return document.getElementById('rs-cs_inst_name').value;") == ""
    assert _js(drv, "return document.getElementById('rs-cs_inst_name').closest('label').textContent;").startswith("ChemStation's name for this GC")
    assert _js(drv, "return !!document.querySelector('[data-testid=use-cs-name]');") is False     # GC-2's names agree
    assert _js(drv, "return Array.from(document.getElementById('rs-default_method').options)"
                    ".map(o => o.value).filter(Boolean);") == ["D7096.M", "SIMDISB.M"]
    # item 10: locked until 1-9; the trial (item 9) needs 1-8
    assert _js(drv, "return document.querySelector('[data-testid=control-switch]').disabled;") is True
    assert _text(drv, "control-text").startswith("Off · locked until ")
    assert _js(drv, "return document.querySelector('[data-testid=start-trial]').disabled;") is True
    assert _text(drv, "trial-why").startswith("needs ")
    # item 6 points at Settings → Alerts
    assert _item(drv, 6, "return li.querySelector('a').getAttribute('href');") == "/settings#alerts"

    # a bad setting is refused in its item (the QC vial on the Blank's), nothing saved
    _js(drv, "document.getElementById('rs-qc_vial').value = '1';")
    click_when_ready(drv, "[data-testid=save-tray]")
    _unlock(drv, pw)
    assert _wait(lambda: _item(drv, 4, "const m = li.querySelector('.rs-msg'); return m && m.classList.contains('err');"), timeout=30)
    assert get(port, "/api/instruments/gc2/run-setup")[1]["settings"]["qc_vial"] == 2
    # a good one is saved (one unlock), then put back
    _js(drv, "document.getElementById('rs-qc_vial').value = '3';")
    click_when_ready(drv, "[data-testid=save-tray]")
    assert _wait(lambda: get(port, "/api/instruments/gc2/run-setup")[1]["settings"]["qc_vial"] == 3, timeout=30)
    assert _wait(lambda: _js(drv, "return document.getElementById('rs-qc_vial').value;") == "3")
    _js(drv, "document.getElementById('rs-qc_vial').value = '2';")
    click_when_ready(drv, "[data-testid=save-tray]")
    assert _wait(lambda: get(port, "/api/instruments/gc2/run-setup")[1]["settings"]["qc_vial"] == 2, timeout=30)
    assert not _js(drv, "return document.getElementById('admin-dialog').open;")

    # item 7: a person's tick, then untick
    click_when_ready(drv, "[data-testid=tick-7]")
    assert _wait(lambda: _item(drv, 7, "return li.dataset.state;") == "done", timeout=30)
    assert _text(drv, "tick-7") == "Untick"
    click_when_ready(drv, "[data-testid=tick-7]")
    assert _wait(lambda: _item(drv, 7, "return li.dataset.state;") != "done", timeout=30)
    # the timeline, on demand
    _js(drv, "const d = document.querySelector('[data-testid=timeline-details]'); d.open = true; d.dispatchEvent(new Event('toggle'));")
    assert _wait(lambda: len(_item(drv, 7, "return li.querySelector('.rs-timeline').textContent;")) > 0)
    _shot(drv, "run-setup.png")
    assert _page_errors(drv) == []


def test_run_setup_uses_chemstation_s_name(hub):
    """Item 2 on GC-3, whose ChemStation calls it "GC 3": the button saves that name
    as cs_settings.cs_inst_name (what the hub sends as a go's instrument_name)."""
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc3/run-setup")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-item]').length;") == 10)
    assert _wait(lambda: _text(drv, "use-cs-name") == "Use 'GC 3'")
    assert "ChemStation calls this GC 'GC 3'; the hub sends 'GC-3'" in _item(drv, 2, "return li.textContent;")
    click_when_ready(drv, "[data-testid=use-cs-name]")
    _unlock(drv, pw)
    assert _wait(lambda: get(port, "/api/instruments/gc3/run-setup")[1]["settings"]["cs_inst_name"] == "GC 3", timeout=30)
    assert _wait(lambda: _js(drv, "return document.getElementById('rs-cs_inst_name').value;") == "GC 3")
    assert _wait(lambda: not _js(drv, "return !!document.querySelector('[data-testid=use-cs-name]');"), timeout=30)
    assert _page_errors(drv) == []
```

- [ ] **Step 2: Run it and see it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q -k run_setup`
Expected: FAIL both tests at the first `_wait(... == 10)`: lane H's route renders `run_setup.html`, which does not exist yet.

- [ ] **Step 3: Write the template.** Create `templates/run_setup.html`:

```html
{% extends "_layout.html" %}
{#- v9 lane U: a GC's run setup page (spec §14; the approved run-setup-v2
    mockup): ten items in order, each saying what it needs and who does it,
    derived from live facts by the hub (run_setup_rules) and worded by lane J's
    GCRunSetupLogic. Changes need the admin password (the page's one unlock).
    static/js/run_setup_page.js; text only; no inline script. -#}
{% block title %}{{ instrument_name or instrument_id }} · Run setup{% endblock %}
{% block head %}<link rel="stylesheet" href="{{ url_for('static', filename='css/gc_pages.css') }}?v=4">
<link rel="stylesheet" href="{{ url_for('static', filename='css/controls.css') }}?v=1">
<link rel="stylesheet" href="{{ url_for('static', filename='css/run.css') }}?v=1">{% endblock %}
{% block topbar %}
  <nav class="crumbs" aria-label="Breadcrumb">
    <a href="/instruments">Instruments</a><span class="sep ico ico-chev" aria-hidden="true"></span>
    <a id="crumb-inst" href="/instruments/{{ instrument_id|urlencode }}">{{ instrument_name or instrument_id }}</a><span class="sep ico ico-chev" aria-hidden="true"></span>
    <b>Run setup</b>
  </nav>
  <span class="pill" id="rs-count" data-testid="setup-count">…</span>
  <span class="pill held" id="rs-lock" data-testid="control-pill">Remote control locked</span>
  <span class="spacer"></span>
  <a class="btn btn-sm" id="open-run" data-testid="open-run" href="/instruments/{{ instrument_id|urlencode }}/run">Open the run page</a>
{% endblock %}
{% block content %}
<main class="content" id="main" data-testid="run-setup-page" data-instrument="{{ instrument_id }}" data-name="{{ instrument_name or instrument_id }}">
  <div class="rs-wrap">
    <div class="rs-intro">
      <h2 id="rs-heading">Let the hub run {{ instrument_name or instrument_id }}</h2>
      <p>From "bridge off" to "the hub can start and stop runs". Do them in order; a later item may wait on an earlier one.
        Items with a check are proven by the GC itself and re-checked all the time; items 7 and 9 are a person's tick.</p>
      <div class="progress" id="rs-bar" role="progressbar" aria-label="Run setup progress" aria-valuemin="0" aria-valuemax="10" aria-valuenow="0"><span id="rs-bar-fill"></span></div>
      <p id="rs-summary" data-testid="setup-summary"></p>
    </div>
    <ol class="card rs-list" id="rs-list" data-testid="setup-items" aria-label="Run setup, item by item"></ol>
  </div>
</main>
{% include "_confirm_dialog.html" %}
{% endblock %}
{% block scripts %}
<script src="{{ url_for('static', filename='js/sequence_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_setup_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_view.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/confirm_dialog.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_setup_page.js') }}?v=1"></script>
{% endblock %}
```

- [ ] **Step 4: Write the page's script.** Create `static/js/run_setup_page.js`:

```js
/* run_setup_page.js (v9 lane U): a GC's run setup page (spec §14).

   Reads GET /api/instruments/<iid>/{run-setup, qc, chemstation,
   chemstation/methods}; the hub derives every item (run_setup_rules.items)
   and lane J's GCRunSetupLogic words it. What a person changes here:
   item 1 (the bridge), 2 ("Use '<ChemStation's name>'" when the names
   differ), 4 (tray and vials, ChemStation's name for the GC), 5 (which result column each LEM
   test is read from), 7 and 9 (ticks), 9's 60-minute supervised trial (typed
   GC name, "someone is at the PC") and 10 (the remote-control switch, locked
   until 1-9 are done). Every change goes through GCShell.adminPost (the
   page's one unlock); a refusal shows in its item. An item being edited is
   not redrawn by a live update. Text only. */
(function () {
    'use strict';
    const S = window.GCShell;
    const U = window.GCUi;
    const SL = window.GCSequenceLogic;
    const RS = window.GCRunSetupLogic;
    const RV = window.GCRunView;
    const C = window.GCConfirm;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const MAIN = $('main');
    const IID = MAIN.dataset.instrument;
    const NAME = MAIN.dataset.name || IID;
    const BASE = '/api/instruments/' + enc(IID);
    const ADMIN = '/api/admin/instruments/' + enc(IID);
    const INT_FIELDS = [['tray_size', 'Tray size'], ['blank_vial', 'Blank vial'], ['qc_vial', 'QC vial'], ['cal_vial', 'CAL vial']];
    const MORE_FIELDS = [['stuck_minutes', 'Stuck after (min)'], ['verdict_minutes', 'QC result late after (min)']];

    const st = { cl: null, qc: null, cs: null, methods: { methods: [], result_columns: [] }, loadedAt: 0, loaded: false };
    const msgs = {};
    const DIRTY = new Set();

    // ── load ────────────────────────────────────────────────────────────────
    async function load(background) {
        const bg = background === true;
        const [cl, qc, cs, m] = await Promise.all([
            S.getJSON(BASE + '/run-setup', bg), S.getJSON(BASE + '/qc', bg),
            S.getJSON(BASE + '/chemstation', bg), S.getJSON(BASE + '/chemstation/methods', bg)]);
        st.loadedAt = Date.now();
        if (cl.status !== 200 || !cl.body) {
            $('rs-list').replaceChildren(h('li', { className: 'rs-item' }, h('span'),
                h('p', { className: 'rs-msg err', text: (cl.body && cl.body.error) || ('The hub answered HTTP ' + cl.status + '.') }),
                h('button', { type: 'button', className: 'btn btn-sm', text: 'Try again', onclick: () => load(false) })));
            return;
        }
        st.cl = RS.fromChecklist(cl.body, st.loadedAt);
        st.qc = qc.status === 200 ? RV.fromQcView(qc.body) : null;
        st.cs = cs.status === 200 ? RV.fromChemstation(cs.body, st.loadedAt) : null;
        if (m.status === 200 && m.body) st.methods = m.body;
        st.loaded = true;
        render();
    }

    // ── render ──────────────────────────────────────────────────────────────
    function settings() { return Object.assign({}, SL.SETTINGS_DEFAULTS, (st.cl && st.cl.settings) || {}); }

    function busy(li) {
        const n = +li.dataset.item;
        const a = document.activeElement;
        return DIRTY.has(n) || !!(a && a !== document.body && li.contains(a) && a.tagName !== 'BUTTON');
    }

    function render() {
        const cl = st.cl;
        $('rs-count').textContent = cl.done + ' of ' + cl.total;
        const cv = RS.controlView(cl, cl.controlEnabled);
        $('rs-lock').textContent = cv.on ? 'Remote control on' : 'Remote control locked';
        $('rs-lock').className = 'pill ' + (cv.on ? 'final' : 'held');
        $('rs-summary').textContent = RS.summaryText(cl);
        $('rs-bar').setAttribute('aria-valuenow', String(cl.done));
        $('rs-bar-fill').style.width = Math.round(100 * cl.done / (cl.total || 10)) + '%';
        document.title = NAME + ' · Run setup · GC Hub';
        const states = RS.itemStates(cl.items);
        const list = $('rs-list');
        for (const it of cl.items) {
            const old = list.querySelector('li[data-item="' + it.item + '"]');
            if (old && busy(old)) continue;
            const el = itemEl(it, states[it.item]);
            if (old) old.replaceWith(el); else list.appendChild(el);
        }
    }

    function itemEl(it, state) {
        const msg = msgs[it.item];
        const more = (EXTRA[it.item] || (() => []))(it);
        return h('li', { className: 'rs-item' + (state === 'current' ? ' current' : ''), 'data-item': it.item, 'data-state': state, 'data-testid': 'setup-item' },
            h('span', { className: 'rs-g', 'data-state': state, role: 'img', 'aria-label': state === 'done' ? 'Done' : 'Item ' + it.item + ': ' + state },
                state === 'done' ? S.icon('check') : String(it.item)),
            h('div', { className: 'rs-t' },
                h('h3', { text: it.item + ' · ' + it.title }),
                it.detail ? h('p', { className: 'rs-d', text: it.detail }) : null,
                ...more,
                msg ? h('p', { className: 'rs-msg ' + (msg.kind || ''), role: 'status', text: msg.text }) : null),
            h('div', { className: 'rs-who', text: RS.whoText(it, Date.now(), st.loadedAt) }));
    }

    function switchEl(testid, on, label, disabled, onchange) {
        return h('label', { className: 'switch' },
            h('input', { type: 'checkbox', role: 'switch', 'data-testid': testid, checked: on, disabled: disabled ? true : null, onchange }),
            h('span', { className: 'track', 'aria-hidden': 'true' }),
            h('span', { 'data-testid': testid.replace('-switch', '-text'), text: label }));
    }

    function field(key, label, value, attrs) {
        return h('label', { className: 'field' + (attrs && attrs.wide ? ' wide' : '') }, h('span', { text: label }),
            h('input', Object.assign({ type: 'text', id: 'rs-' + key, value: value === null || value === undefined ? '' : String(value),
                                       spellcheck: 'false' }, (attrs && attrs.input) || {})));
    }

    const EXTRA = {
        2: (it) => {
            const v = RS.csNameView(it, st.cs ? st.cs.block : null, settings(), NAME);
            if (!v) return [];
            return [h('p', { className: 'rs-d', text: v.text }),
                    h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'use-cs-name', text: v.label,
                        onclick: () => post(ADMIN + '/chemstation/settings', { settings: { cs_inst_name: v.name } }, it.item,
                                            "Saved: the hub now sends '" + v.name + "' to the GC PC.") }))];
        },
        1: (it) => {
            const on = settings().bridge_enabled === true;
            return [switchEl('bridge-switch', on, on ? 'Bridge on' : 'Bridge off', false, (ev) => {
                const want = ev.target.checked;
                ev.target.checked = !want;
                post(ADMIN + '/chemstation/settings', { settings: { bridge_enabled: want } }, it.item,
                     want ? 'Bridge on: sent to the GC PC at its next check-in.' : 'Bridge off.');
            })];
        },
        4: (it) => {
            const s = settings();
            const methods = (st.methods.methods || []).slice();
            if (s.default_method && !methods.includes(s.default_method)) methods.unshift(s.default_method);
            const sel = h('select', { id: 'rs-default_method', 'aria-label': 'Default method' },
                h('option', { value: '', text: methods.length ? '— choose —' : 'No methods from the GC PC yet' }),
                ...methods.map(n => h('option', { value: n, text: n, selected: n === s.default_method ? true : null })));
            return [
                h('div', { className: 'rs-fields' },
                    ...INT_FIELDS.map(([k, label]) => field(k, label, s[k], { input: { inputmode: 'numeric' } })),
                    field('cal_name', 'CAL name', s.cal_name, { wide: true, input: { maxlength: 40 } }),
                    field('cs_inst_name', RS.CS_NAME_LABEL, s.cs_inst_name, { wide: true, input: { maxlength: 40, placeholder: NAME } }),
                    h('label', { className: 'field wide' }, h('span', { text: 'Default method' }), sel)),
                h('details', { className: 'more' }, h('summary', { text: 'When to alert' }),
                    h('div', { className: 'rs-fields' }, ...MORE_FIELDS.map(([k, label]) => field(k, label, s[k], { input: { inputmode: 'numeric' } })))),
                h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'save-tray',
                                                             text: 'Save tray and vials', onclick: () => saveTray(it.item) })),
            ];
        },
        5: (it) => {
            const rows = RS.pairingRows(st.qc ? st.qc.pairing : []);
            if (!rows.length) {
                return [h('p', { className: 'caption' }, "LEM names no QC sample for this GC yet, or its LEM machine isn't chosen: ",
                    h('a', { className: 'link', href: '/instruments/' + enc(IID) + '?edit=1', text: 'choose the LEM machine' }), '.')];
            }
            const cols = (st.methods.result_columns || []).slice();
            return [
                h('div', { className: 'tablewrap' }, h('table', { className: 'tbl rs-mini', 'data-testid': 'pairing' },
                    h('thead', {}, h('tr', {}, ...['LEM test', 'Hub column', 'LEM read', 'Hub has', ''].map(t => h('th', { scope: 'col', text: t })))),
                    h('tbody', {}, ...rows.map(r => h('tr', {},
                        h('td', { text: r.test }),
                        h('td', {}, h('select', { 'data-test': r.test, 'aria-label': 'Hub column for ' + r.test },
                            ...(cols.includes(r.column) ? cols : [r.column].concat(cols)).map(c => h('option', { value: c, text: c, selected: c === r.column ? true : null })))),
                        h('td', { text: r.lem }), h('td', { text: r.hub }),
                        h('td', { className: r.state === 'matches' ? 'ok' : (r.state === 'differs' ? 'bad' : ''), text: r.text })))))),
                h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'save-columns',
                                                             text: 'Save columns', onclick: () => saveColumns(it.item) })),
            ];
        },
        6: () => [h('p', { className: 'caption' }, 'The ntfy topic and a test are set in ',
            h('a', { className: 'link', href: '/settings#alerts', text: 'Settings › Alerts' }), '.')],
        7: (it) => [
            h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm' + (it.done ? '' : ' btn-primary'), 'data-testid': 'tick-7',
                text: it.done ? 'Untick' : 'They match · tick it', onclick: () => tick(7, !it.done) })),
            timelineDetails(),
        ],
        9: (it) => {
            const tv = RS.trialView(st.cl, Date.now());
            const tries = RS.tryRows(st.cl.trial, Date.now());
            const anyTry = Object.keys(st.cl.trial.tries || {}).length > 0;
            return [
                h('p', { className: 'rs-d', 'data-testid': 'trial-text', text: tv.text }),
                anyTry ? h('ul', { className: 'rs-tries' }, ...tries.map(t => h('li', {}, h('b', { text: t.label }), h('span', { text: t.text })))) : null,
                h('div', { className: 'row' },
                    tv.open
                        ? h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'end-trial', text: 'End the trial', onclick: endTrial })
                        : h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'start-trial', text: 'Start a 60-minute trial',
                                        disabled: !tv.canStart ? true : null, onclick: startTrial }),
                    tv.why ? h('span', { className: 'caption', 'data-testid': 'trial-why', text: tv.why }) : null,
                    h('button', { type: 'button', className: 'btn btn-ghost btn-sm', 'data-testid': 'tick-9',
                                  text: it.done ? 'Untick' : 'Each one worked · tick it', onclick: () => tick(9, !it.done) })),
            ];
        },
        10: (it) => {
            const cv = RS.controlView(st.cl, st.cl.controlEnabled);
            return [switchEl('control-switch', cv.on, cv.text, !cv.canChange, async (ev) => {
                const want = ev.target.checked;
                ev.target.checked = !want;
                if (want) {
                    const a = await C.ask({ title: 'Turn on remote control for ' + NAME + '?', ok: 'Turn it on',
                        text: 'The hub may start ' + NAME + "'s vials one at a time, only when its gate says go. Turning it off here, " +
                              "or Allow remote control off at the PC, stops control at once." });
                    if (!a) return;
                }
                post(ADMIN + '/chemstation/settings', { control_enabled: want }, it.item, want ? 'Remote control is on.' : 'Remote control is off.');
            })];
        },
    };

    function timelineDetails() {
        const box = h('div', { className: 'rs-timeline' });
        const det = h('details', { className: 'more', 'data-testid': 'timeline-details' }, h('summary', { text: 'Show the timeline' }), box);
        det.addEventListener('toggle', async () => {
            if (!det.open || box.childElementCount) return;
            box.replaceChildren(h('p', { className: 'caption', text: 'Loading…' }));
            const r = await S.getJSON(BASE + '/chemstation/timeline?limit=100');
            const b = r.body;
            const events = Array.isArray(b) ? b : ((b && (b.events || b.timeline)) || []);
            if (r.status !== 200) { box.replaceChildren(h('p', { className: 'rs-msg err', text: (b && b.error) || ('HTTP ' + r.status) })); return; }
            if (!events.length) { box.replaceChildren(h('p', { className: 'caption', text: "No runs seen yet: the timeline fills as the GC PC reports ChemStation's states." })); return; }
            box.replaceChildren(h('table', { className: 'tbl rs-mini' },
                h('thead', {}, h('tr', {}, ...['When', 'What', 'Method', 'Data file'].map(t => h('th', { scope: 'col', text: t })))),
                h('tbody', {}, ...events.map(e => h('tr', {},
                    h('td', { text: SL.hubClock(e.at) || String(e.at || '') }),
                    h('td', { text: String(e.kind || '') + (e.from_state || e.to_state ? ' ' + (e.from_state || '?') + ' → ' + (e.to_state || '?') : '') }),
                    h('td', { text: e.method || '' }), h('td', { text: e.data_file || '' }))))));
        });
        return det;
    }

    // ── changes (admin) ─────────────────────────────────────────────────────
    async function post(path, body, item, okText) {
        msgs[item] = null;
        const r = await S.adminPost(path, body, { quiet: true });
        if (!r || r.status === 403) return false;
        if (r.status === 200) {
            msgs[item] = { text: okText || 'Saved.', kind: 'ok' };
            DIRTY.delete(item);
            await load(true);
            return true;
        }
        msgs[item] = { text: r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.')), kind: 'err' };
        DIRTY.delete(item);
        if (st.cl) {
            const li = $('rs-list').querySelector('li[data-item="' + item + '"]');
            const keep = li ? Array.from(li.querySelectorAll('input[id], select[id]')).map(e => [e.id, e.value]) : [];
            render();
            for (const [id, v] of keep) { const e = $(id); if (e) e.value = v; }
        }
        return false;
    }

    function readInt(key, label) {
        const v = $('rs-' + key).value.trim();
        if (!/^\d+$/.test(v)) throw new Error(label + ' must be a whole number.');
        return parseInt(v, 10);
    }

    function saveTray(item) {
        const out = {};
        try {
            for (const [k, label] of INT_FIELDS.concat(MORE_FIELDS)) out[k] = readInt(k, label);
        } catch (e) {
            msgs[item] = { text: e.message, kind: 'err' };
            DIRTY.delete(item);
            render();
            return null;
        }
        const cal = $('rs-cal_name').value.trim();
        out.cal_name = cal || null;
        out.cs_inst_name = $('rs-cs_inst_name').value.trim() || null;       // empty: the GC's display name
        out.default_method = $('rs-default_method').value || null;
        return post(ADMIN + '/chemstation/settings', { settings: out }, item, 'Saved.');
    }

    function saveColumns(item) {
        const cols = {};
        $('rs-list').querySelectorAll('li[data-item="5"] select[data-test]').forEach(sel => { cols[sel.dataset.test] = sel.value; });
        return post(ADMIN + '/chemstation/settings', { settings: { qc_columns: cols } }, item, 'Columns saved.');
    }

    function tick(item, done) {
        return post(ADMIN + '/run-setup/tick', { item, done }, item, done ? 'Ticked, with your name.' : 'Unticked.');
    }

    async function startTrial() {
        const a = await C.ask({ title: 'Start a 60-minute trial on ' + NAME + '?', typed: NAME, check: 'Someone is at the PC, with a blank vial on the tray',
            ok: 'Start the trial',
            text: 'For 60 minutes the hub may start blank-vial runs on ' + NAME + ', one at a time: try loading a method, one vial, ' +
                  'a pause before the next and an abort. The trial ends by itself; ending it is logged.' });
        if (a) post(ADMIN + '/run-setup/trial', { confirm: a.typed }, 9, 'The trial is open for 60 minutes.');
    }

    function endTrial() { return post(ADMIN + '/run-setup/trial', { end: true }, 9, 'The trial has ended.'); }

    // ── wiring ──────────────────────────────────────────────────────────────
    $('rs-list').addEventListener('input', (ev) => {
        const li = ev.target.closest('li[data-item]');
        if (li && ev.isTrusted) DIRTY.add(+li.dataset.item);
    });
    let reloadTimer = null;
    function reloadSoon() { clearTimeout(reloadTimer); reloadTimer = setTimeout(() => load(true), 500); }
    if (window.GCLiveAdapter) {
        window.GCLiveAdapter.subscribe((u) => { if (u.reset || (u.instruments || []).includes(IID)) reloadSoon(); });
    }
    setInterval(() => { if (st.loaded) render(); }, 15000);
    setInterval(() => load(true), 60000);
    S.addRecent({ href: location.pathname, label: NAME + ' · Run setup' });
    load(false);

    window.GCRunSetupPage = { state: st, reload: () => load(false) };
})();
```

- [ ] **Step 5: Hold it to the static rules.** In `tests/test_ui_v31_static.py`, add `"run_setup_page.js"` to the end of `JS` and `"run_setup.html"` to the end of `TEMPLATES`.

- [ ] **Step 6: Run the tests.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_ui_v31_static.py -q`
Expected: passed.

- [ ] **Step 7: Commit.**

```bash
git add templates/run_setup.html static/js/run_setup_page.js tests/test_ui_run_smoke.py tests/test_ui_v31_static.py
git commit -m "v9 U: the run setup page (ten items, tray and vials, columns, ticks, the trial, the switch)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U7: Settings → Alerts (`alerts_settings.js`)

**Files:** Create `static/js/alerts_settings.js`, `tests/js/alerts_settings.test.js`; Modify `templates/settings.html`, `static/js/settings_logic.js`, `tests/js/settings_logic.test.js`, `static/css/settings.css`, `tests/js/run.js`, `tests/test_ui_run_smoke.py`.

- [ ] **Step 1: Write the failing node test.** Create `tests/js/alerts_settings.test.js`:

```js
// alerts_settings.js (v9 lane U): Settings → Alerts' pure parts: the event
// list in plain words, the status line, the subscribe link, the topic rule,
// the save body (only what changed; "generate" makes a topic on the hub;
// a token is kept unless replaced or removed) and the QR code's SVG path.
const A = require('../../static/js/alerts_settings.js');
const U = require('../../static/js/ui_logic.js');

const NOW = new Date(2026, 11, 1, 14, 28).getTime();

module.exports = (t) => {
    t.eq(A.EVENTS.map(e => e[0]), ['qc-failed', 'sequence-paused', 'qc-late', 'qc-no-limits', 'agent-offline', 'pc-used',
        'agent-restarted', 'ran-offline', 'sequence-started', 'sequence-finished', 'qc-only-ended']);
    // the hub's events, in this order; one the page doesn't know keeps its key as its label
    t.eq(A.eventRows({ 'sequence-started': false, mystery: true, 'qc-failed': true }), [
        { key: 'qc-failed', label: 'A QC failed', priority: 'urgent', on: true },
        { key: 'sequence-started', label: 'A sequence started', priority: 'default', on: false },
        { key: 'mystery', label: 'mystery', priority: 'default', on: true }]);
    t.eq(A.eventRows(null), []);

    t.eq(A.host('https://ntfy.sh/'), 'ntfy.sh');
    t.eq(A.host('https://push.example.com:8443'), 'push.example.com:8443');
    t.eq(A.subscribeUrl({ server: 'https://ntfy.sh', topic: 'abc', subscribe_url: null }), 'https://ntfy.sh/abc');
    t.eq(A.subscribeUrl({ server: 'https://ntfy.sh/', topic: 'abc', subscribe_url: 'https://ntfy.sh/abc' }), 'https://ntfy.sh/abc');
    t.eq(A.subscribeUrl({ server: 'https://ntfy.sh', topic: null }), null);
    t.eq(A.validTopic('a_B-9'), true);
    t.eq(A.validTopic('bad topic'), false);
    t.eq(A.validTopic(''), false);
    t.eq(A.validTopic('x'.repeat(65)), false);

    t.eq(A.statusText(null, NOW), { text: 'Checking…', tone: 'never' });
    t.eq(A.statusText({ server: 'https://ntfy.sh', topic: null, events: {} }, NOW),
        { text: 'Not set up: make a topic, save, then send a test to your phone.', tone: 'held' });
    t.eq(A.statusText({ server: 'https://ntfy.sh', topic: 'abc', test_sent_at: null, events: { a: true } }, NOW),
        { text: 'Sending to ntfy.sh/abc · send a test to finish setting up (run setup item 6).', tone: 'held' });
    const sent = new Date(2026, 11, 1, 14, 20).toISOString();
    t.eq(A.statusText({ server: 'https://ntfy.sh', topic: 'abc', test_sent_at: sent, events: { a: true, b: false, c: true } }, NOW),
        { text: 'Sending to ntfy.sh/abc · 2 of 3 alerts on · test sent ' + U.clockTime(sent, NOW), tone: 'final' });

    // the save body: only what changed
    const cur = { server: 'https://ntfy.sh', topic: 'abc', has_token: true, events: { 'qc-failed': true, 'sequence-started': true } };
    t.eq(A.saveBody({ server: 'https://ntfy.sh', topic: 'abc', token: '', tokenClear: false,
                      events: { 'qc-failed': true, 'sequence-started': true } }, cur), { body: {}, error: null });
    t.eq(A.saveBody({ server: ' https://push.example.com ', topic: 'xyz', token: 'tk_1', tokenClear: false,
                      events: { 'qc-failed': true, 'sequence-started': false } }, cur),
        { body: { server: 'https://push.example.com', topic: 'xyz', token: 'tk_1', events: { 'sequence-started': false } }, error: null });
    // an empty server is the default (no change here); an empty topic clears it; Remove the token clears it
    t.eq(A.saveBody({ server: '', topic: '', token: 'ignored', tokenClear: true, events: {} }, cur),
        { body: { topic: '', token: '' }, error: null });
    t.eq(A.saveBody({ server: 'https://ntfy.sh', topic: 'bad topic', token: '', tokenClear: false, events: {} }, cur).error,
        'A topic is 1–64 letters, digits, _ or -.');

    // the QR code: one path of 1x1 squares for the dark modules, with a quiet margin
    const fake = { getModuleCount: () => 3, isDark: (r, c) => r === c };
    t.eq(A.qrPath(fake, 2), { size: 7, d: 'M2 2h1v1h-1z M3 3h1v1h-1z M4 4h1v1h-1z' });
};
```

- [ ] **Step 2: Add it to the runner.** In `tests/js/run.js`, append `'./alerts_settings.test.js'` to the end of the `tests` array.

- [ ] **Step 3: Write the failing Settings tests.** In `tests/js/settings_logic.test.js`, replace its first two section assertions:

```js
    t.eq(S.SECTIONS.map((s) => s.id),
        ['browser', 'flags', 'bestfit', 'findings', 'compare', 'standards', 'qbench', 'lem', 'server']);
    t.eq(S.SECTIONS.filter((s) => s.audience === 'admin').map((s) => s.id),
        ['bestfit', 'findings', 'compare', 'standards', 'lem']);
```

with:

```js
    t.eq(S.SECTIONS.map((s) => s.id),
        ['browser', 'flags', 'bestfit', 'findings', 'compare', 'standards', 'qbench', 'lem', 'alerts', 'server']);
    t.eq(S.SECTIONS.filter((s) => s.audience === 'admin').map((s) => s.id),
        ['bestfit', 'findings', 'compare', 'standards', 'lem', 'alerts']);
```

and append to `tests/test_ui_run_smoke.py`:

```python
def test_settings_alerts_section(tmp_path):
    """Its own hub (ui_setup_demo: no sequence, so nothing is ever enqueued while a
    topic is set); Send test is never pressed (lane U contract note 7)."""
    import re
    ui_setup_demo.build(tmp_path)
    with booted(tmp_path) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            _open(drv, port, "/settings#alerts")
            assert _wait(lambda: (_text(drv, "alerts-status") or "Checking…") != "Checking…")
            assert _text(drv, "alerts-status") == "Not set up: make a topic, save, then send a test to your phone."
            assert _js(drv, "return !!document.querySelector('#set-nav a[data-section=alerts]');")
            assert _js(drv, "return document.querySelectorAll('#al-event-list input[type=checkbox]').length;") >= 10
            assert _js(drv, "return document.getElementById('al-test').disabled;") is True
            assert _js(drv, "return document.getElementById('al-sub').hidden;") is True
            # New topic: the hub makes one (24 URL-safe characters), through the one unlock
            click_when_ready(drv, "[data-testid=alerts-new-topic]")
            _unlock(drv, pw)
            assert _wait(lambda: re.fullmatch(r"[A-Za-z0-9_-]{24}", _js(drv, "return document.getElementById('al-topic').value;") or ""),
                         timeout=30)
            topic = _js(drv, "return document.getElementById('al-topic').value;")
            assert get(port, "/api/alerts/settings")[1]["topic"] == topic
            assert _text(drv, "alerts-link") == "https://ntfy.sh/" + topic
            assert _js(drv, "return !!document.querySelector('#al-qr svg path') || !document.getElementById('al-qr-note').hidden;")
            # one event off: only that changes
            _js(drv, "document.querySelector('#al-event-list input[data-event=\"sequence-started\"]').click();")
            click_when_ready(drv, "[data-testid=save-alerts]")
            assert _wait(lambda: get(port, "/api/alerts/settings")[1]["events"]["sequence-started"] is False, timeout=30)
            after = get(port, "/api/alerts/settings")[1]
            assert after["topic"] == topic and after["has_token"] is False and after["events"]["qc-failed"] is True
            assert _js(drv, "return document.getElementById('al-test').disabled;") is False
            # a bad topic is refused before anything is sent
            _js(drv, "document.getElementById('al-topic').value = 'bad topic!';")
            click_when_ready(drv, "[data-testid=save-alerts]")
            assert _wait(lambda: (_text(drv, "alerts-msg") or "").startswith("A topic is"))
            assert get(port, "/api/alerts/settings")[1]["topic"] == topic
            assert _page_errors(drv) == []
        finally:
            drv.quit()
```

- [ ] **Step 4: Run them and see them fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./alerts_settings.test.js` (`Cannot find module '../../static/js/alerts_settings.js'`) and `./settings_logic.test.js` (the section list has no `alerts`).

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q -k alerts`
Expected: FAIL at the first `_wait`: there is no `alerts-status` on the page.

- [ ] **Step 5: Write `alerts_settings.js`.** Create `static/js/alerts_settings.js`:

```js
/* alerts_settings.js (v9 lane U): Settings → Alerts (spec §12): the ntfy
   server, the topic (New topic asks the hub for 24 random URL-safe
   characters), an optional access token (never shown again: kept unless
   replaced or removed), a switch per event, the subscribe link and its QR
   code, Send test. GET /api/alerts/settings; changes through
   GCShell.adminPost (the page's one unlock) to /api/admin/alerts/settings
   and /api/admin/alerts/test. The QR code is drawn with createElementNS from
   qrcode-generator (jsDelivr, like Plotly from its CDN); without it, the link
   alone and a line saying why. Pure parts are module.exports for
   tests/js/alerts_settings.test.js. Every string is set with textContent. */
(function (root) {
    'use strict';
    const U = root.GCUi || (typeof require !== 'undefined' ? require('./ui_logic.js') : null);

    const DEFAULT_SERVER = 'https://ntfy.sh';
    const TOPIC_RE = /^[A-Za-z0-9_-]{1,64}$/;
    // alerts_text.EVENTS (lane P) in the order a person reads them, with plain words
    const EVENTS = [
        ['qc-failed', 'A QC failed', 'urgent'],
        ['sequence-paused', 'A sequence paused for a run problem', 'urgent'],
        ['qc-late', 'A QC result is late', 'urgent'],
        ['qc-no-limits', "A QC can't be judged: LEM's limits are missing", 'urgent'],
        ['agent-offline', 'A GC PC stopped answering during a sequence', 'urgent'],
        ['pc-used', 'Someone started a run at the PC', 'high'],
        ['agent-restarted', "A GC PC's agent restarted mid-sequence", 'high'],
        ['ran-offline', 'A GC ran on its own while the hub was unreachable', 'default'],
        ['sequence-started', 'A sequence started', 'default'],
        ['sequence-finished', 'A sequence finished', 'default'],
        ['qc-only-ended', 'QC only ended', 'default'],
    ];

    function eventRows(events) {
        const ev = events && typeof events === 'object' ? events : {};
        const known = EVENTS.filter(([k]) => Object.prototype.hasOwnProperty.call(ev, k))
            .map(([key, label, priority]) => ({ key, label, priority, on: ev[key] === true }));
        const others = Object.keys(ev).filter(k => !EVENTS.some(([x]) => x === k))
            .map(key => ({ key, label: key, priority: 'default', on: ev[key] === true }));
        return known.concat(others);
    }

    function host(server) {
        return String(server || '').replace(/^https?:\/\//, '').replace(/\/+$/, '');
    }

    function subscribeUrl(a) {
        if (!a || !a.topic) return null;
        if (typeof a.subscribe_url === 'string' && a.subscribe_url) return a.subscribe_url;
        return String(a.server || DEFAULT_SERVER).replace(/\/+$/, '') + '/' + a.topic;
    }

    function validTopic(t) { return typeof t === 'string' && TOPIC_RE.test(t); }

    function statusText(a, nowMs) {
        if (!a) return { text: 'Checking…', tone: 'never' };
        if (!a.topic) return { text: 'Not set up: make a topic, save, then send a test to your phone.', tone: 'held' };
        const where = 'Sending to ' + host(a.server) + '/' + a.topic;
        if (!a.test_sent_at) return { text: where + ' · send a test to finish setting up (run setup item 6).', tone: 'held' };
        const ev = a.events && typeof a.events === 'object' ? a.events : {};
        const keys = Object.keys(ev);
        const on = keys.filter(k => ev[k] === true).length;
        return { text: where + ' · ' + on + ' of ' + keys.length + ' alerts on · test sent ' + U.clockTime(a.test_sent_at, nowMs), tone: 'final' };
    }

    /** {body, error}: only what changed. form = {server, topic, token, tokenClear, events}. */
    function saveBody(form, cur) {
        const c = cur || {};
        const body = {};
        const srv = String(form.server || '').trim();
        if ((srv || DEFAULT_SERVER) !== (c.server || DEFAULT_SERVER)) body.server = srv;
        const topic = String(form.topic || '').trim();
        if (topic !== (c.topic || '')) {
            if (topic && !validTopic(topic)) return { body: {}, error: 'A topic is 1–64 letters, digits, _ or -.' };
            body.topic = topic;
        }
        if (form.tokenClear) body.token = '';
        else if (form.token) body.token = String(form.token);
        const ev = {};
        const was = c.events || {};
        for (const [k, v] of Object.entries(form.events || {})) if (was[k] !== v) ev[k] = v;
        if (Object.keys(ev).length) body.events = ev;
        return { body, error: null };
    }

    /** The QR code's dark modules as one SVG path of 1x1 squares, with a quiet margin. */
    function qrPath(qr, margin) {
        const n = qr.getModuleCount();
        const m = margin || 0;
        const parts = [];
        for (let r = 0; r < n; r++) {
            for (let c = 0; c < n; c++) if (qr.isDark(r, c)) parts.push('M' + (c + m) + ' ' + (r + m) + 'h1v1h-1z');
        }
        return { size: n + 2 * m, d: parts.join(' ') };
    }

    const pure = { DEFAULT_SERVER, EVENTS, eventRows, host, subscribeUrl, validTopic, statusText, saveBody, qrPath };
    root.GCAlerts = pure;
    if (typeof module !== 'undefined' && module.exports) { module.exports = pure; return; }
    if (typeof document === 'undefined') return;

    // ── the section ─────────────────────────────────────────────────────────
    const $ = (id) => document.getElementById(id);
    let cur = null;

    function msg(text, kind) {
        const m = $('alerts-msg');
        m.textContent = text || '';
        m.className = 'msg' + (kind ? ' ' + kind : '');
    }

    function drawQr(url) {
        const box = $('al-qr');
        box.replaceChildren();
        const make = root.qrcode;
        let q = null;
        if (typeof make === 'function') {
            try { q = make(0, 'M'); q.addData(url); q.make(); } catch (_e) { q = null; }
        }
        $('al-qr-note').hidden = !!q;
        box.hidden = !q;
        if (!q) return;
        const p = qrPath(q, 2);
        const NS = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(NS, 'svg');
        svg.setAttribute('viewBox', '0 0 ' + p.size + ' ' + p.size);
        svg.setAttribute('shape-rendering', 'crispEdges');
        const path = document.createElementNS(NS, 'path');
        path.setAttribute('d', p.d);
        svg.appendChild(path);
        box.appendChild(svg);
    }

    function render() {
        const s = statusText(cur, Date.now());
        $('al-status').textContent = s.text;
        $('al-glyph').className = 'glyph ' + s.tone;
        if (!cur) return;
        $('al-server').value = cur.server || '';
        $('al-topic').value = cur.topic || '';
        $('al-token').value = '';
        $('al-token').placeholder = cur.has_token ? 'Leave empty to keep the saved token' : 'None';
        $('al-token-clear-wrap').hidden = !cur.has_token;
        $('al-token-clear').checked = false;
        const S = root.GCShell;
        $('al-event-list').replaceChildren(...eventRows(cur.events).map(e => S.h('label', { className: 'check al-ev' },
            S.h('input', { type: 'checkbox', 'data-event': e.key, checked: e.on }), S.h('span', { text: e.label }),
            e.priority !== 'default' ? S.h('span', { className: 'pri', text: e.priority }) : null)));
        const url = subscribeUrl(cur);
        $('al-sub').hidden = !url;
        $('al-test').disabled = !cur.topic;
        if (url) {
            $('al-link').textContent = url;
            $('al-link').setAttribute('href', url);
            drawQr(url);
        }
    }

    async function load() {
        const r = await root.GCShell.getJSON('/api/alerts/settings');
        if (r.status === 200 && r.body) { cur = r.body; render(); return; }
        msg((r.body && r.body.error) || ('Alert settings could not be loaded (HTTP ' + r.status + ').'), 'err');
    }

    function form() {
        const events = {};
        document.querySelectorAll('#al-event-list input[data-event]').forEach(b => { events[b.dataset.event] = b.checked; });
        return { server: $('al-server').value, topic: $('al-topic').value, token: $('al-token').value,
                 tokenClear: $('al-token-clear').checked, events };
    }

    async function send(path, body, okText) {
        msg('Saving…');
        const r = await root.GCShell.adminPost(path, body, { quiet: true });
        if (!r || r.status === 403) { msg(''); return false; }
        if (r.status === 200) {
            if (path.endsWith('/settings') && r.body) { cur = r.body; render(); } else await load();
            msg(okText, 'ok');
            return true;
        }
        msg((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'), 'err');
        return false;
    }

    function save() {
        const plan = saveBody(form(), cur);
        if (plan.error) { msg(plan.error, 'err'); return null; }
        if (!Object.keys(plan.body).length) { msg('Nothing changed.'); return null; }
        return send('/api/admin/alerts/settings', plan.body, 'Saved.');
    }

    function newTopic() {
        if (cur && cur.topic && !root.confirm('Make a new topic? Phones subscribed to the old one stop getting alerts until they subscribe again.')) return null;
        return send('/api/admin/alerts/settings', { topic: 'generate' }, 'A new topic is saved: subscribe each phone to it.');
    }

    function sendTest() {
        return send('/api/admin/alerts/test', {}, 'Sent: it should reach each subscribed phone within a few seconds.');
    }

    function init() {
        if (!$('alerts')) return;
        $('al-save').addEventListener('click', save);
        $('al-new-topic').addEventListener('click', newTopic);
        $('al-test').addEventListener('click', sendTest);
        load();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(typeof window !== 'undefined' ? window : globalThis);
```

- [ ] **Step 6: Add the section.** In `static/js/settings_logic.js`, in `SECTIONS`, insert this entry between the `lem` entry and the `server` entry:

```js
        { id: 'alerts', title: 'Alerts', audience: 'admin',
          intro: 'Pushes to phones through ntfy when a QC fails, a sequence pauses or a GC PC stops answering. ' +
                 'They never name a customer or a Lab ID.' },
```

In `templates/settings.html`, insert this section between the `lem` section's closing `</section>` and the `server` section:

```html
    <section class="sec" id="alerts" data-testid="section-alerts" data-audience="admin">
      <div class="about"><h2>Alerts<span class="ico ico-lock lockmark" aria-hidden="true"></span></h2><p class="intro"></p>
        <p class="caption needs">Saving and sending a test need the admin password.</p></div>
      <div class="body">
        <p class="status-line"><span class="glyph never" id="al-glyph" aria-hidden="true"></span><span id="al-status" data-testid="alerts-status">Checking…</span></p>
        <div class="grid3">
          <label class="field wide"><span>ntfy server</span>
            <input type="text" id="al-server" data-testid="alerts-server" spellcheck="false" maxlength="200" placeholder="https://ntfy.sh"></label>
          <div class="field wide"><label for="al-topic">Topic</label>
            <div class="row"><input type="text" id="al-topic" class="grow" data-testid="alerts-topic" spellcheck="false" maxlength="64" placeholder="No topic yet">
              <button type="button" class="btn btn-sm" id="al-new-topic" data-testid="alerts-new-topic">New topic</button></div></div>
          <label class="field wide"><span>Access token (optional)</span>
            <input type="password" id="al-token" data-testid="alerts-token" autocomplete="new-password" spellcheck="false" maxlength="200" placeholder="None"></label>
        </div>
        <label class="check" id="al-token-clear-wrap" hidden><input type="checkbox" id="al-token-clear"> Remove the saved token</label>
        <div class="al-sub" id="al-sub" data-testid="alerts-subscribe" hidden>
          <div class="al-qr" id="al-qr" aria-hidden="true"></div>
          <div><b>Subscribe on each phone</b>
            <p class="caption">Install the ntfy app, then scan this code or open <a class="link" id="al-link" data-testid="alerts-link" target="_blank" rel="noopener noreferrer"></a>.
              Anyone with the topic sees these alerts; they never name a customer or a Lab ID.</p>
            <p class="caption" id="al-qr-note" hidden>QR code unavailable (no internet on this computer): open the link on the phone instead.</p></div>
        </div>
        <fieldset class="al-events" data-testid="alerts-events"><legend>Send these</legend><div id="al-event-list"></div></fieldset>
        <div class="row"><span class="spacer"></span><span class="msg" id="alerts-msg" data-testid="alerts-msg" role="status"></span>
          <button type="button" class="btn btn-sm" id="al-test" data-testid="alerts-test">Send test</button>
          <button type="button" class="btn btn-primary btn-sm" id="al-save" data-testid="save-alerts">Save alerts</button></div>
      </div>
    </section>
```

In the same file, bump `settings.css` and `settings_logic.js` one `?v=` each from whatever they are after lane H's merge (its contract note 21 bumps `settings_logic.js` too), and add these two lines at the end of `{% block scripts %}`, after `settings_page.js`:

```html
<script src="https://cdn.jsdelivr.net/npm/qrcode-generator@1.4.4/qrcode.js"></script>
<script src="{{ url_for('static', filename='js/alerts_settings.js') }}?v=1"></script>
```

Append to `static/css/settings.css`:

```css
/* v9 lane U: Settings → Alerts: the subscribe link with its QR code (dark
   modules on a light tile in both themes, so a phone can scan it), the events */
.al-sub { display: flex; gap: var(--s4); align-items: flex-start; padding: var(--s3); border: 1px solid var(--border-light); border-radius: var(--radius-md); }
.al-sub .caption { margin: var(--s1) 0 0; }
.al-qr { width: 132px; height: 132px; flex: none; padding: 6px; border-radius: var(--radius-sm); background: var(--bg); }
.al-qr svg { width: 100%; height: 100%; display: block; }
.al-qr path { fill: var(--text); }
:root[data-theme="dark"] .al-qr { background: var(--ink); }
:root[data-theme="dark"] .al-qr path { fill: var(--ink-fg); }
.al-events { border: 0; padding: 0; margin: 0; }
.al-events legend { font-weight: 600; padding: 0; margin-bottom: var(--s2); }
#al-event-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s1) var(--s4); }
.al-ev .pri { font-size: var(--fs-xs); color: var(--text-muted); }
@media (max-width: 759.98px) {
    #al-event-list { grid-template-columns: minmax(0, 1fr); }
    .al-sub { flex-direction: column; }
}
```

- [ ] **Step 7: Run the tests.**

Run: `node tests/js/run.js`
Expected: every file PASS (`alerts_settings`, `settings_logic` included); exit 0.

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_ui_contrast.py tests/test_results_settings_pages.py tests/test_ui_results_settings_smoke.py -q -k "alerts or contrast or settings"`
Expected: passed (the alerts section; `settings.css` still on checked tokens; the Settings page's own tests with the new section in its nav).

- [ ] **Step 8: Commit.**

```bash
git add static/js/alerts_settings.js tests/js/alerts_settings.test.js tests/js/run.js templates/settings.html static/js/settings_logic.js tests/js/settings_logic.test.js static/css/settings.css tests/test_ui_run_smoke.py
git commit -m "v9 U: Settings → Alerts (server, topic, token, events, subscribe link and QR, Send test)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U8: The instrument page's Run links, the cards' run line, `GCLive.chemstation()`

**Files:** Modify `static/js/live.js`, `tests/js/live.test.js`, `templates/_layout.html`, `templates/instrument_detail.html`, `static/js/instrument_detail.js`, `templates/instruments_home.html`, `static/js/instruments_home.js`, `static/css/gc_pages.css`, every template that loads `gc_pages.css`, `tests/test_ui_run_smoke.py`.

- [ ] **Step 1: Write the failing node test.** Append to `tests/js/live.test.js`, right before its last line (`};`):

```js
    // v9 lane U: /api/live's `chemstation` summary (cs_status.live_summary) is kept for
    // GCLive.chemstation(); a change of it is a change; the update object is unchanged
    const sc0 = L.applyResponse(L.initialState(), RESP({ reset: true, chemstation: { gc2: { state: 'RUN', sequence_id: 7 } } }));
    t.eq(sc0.state.chemstation, { gc2: { state: 'RUN', sequence_id: 7 } });
    t.eq('chemstation' in sc0.update, false);
    t.eq(L.applyResponse(sc0.state, RESP({ chemstation: { gc2: { state: 'RUN', sequence_id: 7 } } })).update, null);
    const sc1 = L.applyResponse(sc0.state, RESP({ chemstation: { gc2: { state: 'STANDBY', sequence_id: null } } }));
    t.eq(sc1.update.reset, false);
    t.eq(sc1.state.chemstation.gc2.state, 'STANDBY');
    t.eq(L.applyResponse(sc1.state, RESP()).state.chemstation.gc2.state, 'STANDBY');      // absent: the last one stays
    t.eq(L.applyResponse(sc1.state, RESP({ chemstation: [1] })).state.chemstation.gc2.state, 'STANDBY');
    t.eq(L.initialState().chemstation, {});
```

and append to `tests/test_ui_run_smoke.py`:

```python
def test_instrument_pages_link_run_and_run_setup(hub):
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc2")
    assert _wait(lambda: (_text(drv, "open-run-setup") or "").startswith("Run setup · "))
    assert _text(drv, "open-run-setup").endswith(" of 10")
    assert _js(drv, "return document.querySelector('[data-testid=open-run]').getAttribute('href');") == "/instruments/gc2/run"
    assert _js(drv, "return document.querySelector('[data-testid=open-run-setup]').getAttribute('href');") == "/instruments/gc2/run-setup"
    _open(drv, port, "/instruments")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=card-run]').length;") == 3)
    assert _js(drv, "return document.querySelector('[data-instrument=gc2] [data-testid=card-run] a').getAttribute('href');") == \
        "/instruments/gc2/run"
    # the run line follows /api/live's chemstation summary (lane H refreshes it at least every 15 s)
    assert _wait(lambda: len(_js(drv, "return document.querySelector('[data-instrument=gc2] [data-role=card-run-text]')"
                                      ".textContent;") or "") > 0, timeout=40)
    # the card's own link still opens the instrument; the run link sits above it
    assert _js(drv, "const a = document.querySelector('[data-instrument=gc2] [data-testid=card-run] a');"
                    "const r = a.getBoundingClientRect();"
                    "return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) === a;")
    assert _errors(drv) == []
```

- [ ] **Step 2: Run them and see them fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./live.test.js` (`sc0.state.chemstation` is undefined).
Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q -k instrument_pages`
Expected: FAIL at the first `_wait`: there is no `open-run-setup` link.

- [ ] **Step 3: Keep the summary in `live.js`.** In `static/js/live.js`:

Replace
```js
        return { cursor: null, agents: [], notifications_unread: null, hub: null, version: null,
                 tasks: [], server_today: null, seen: false };
```
with
```js
        return { cursor: null, agents: [], notifications_unread: null, hub: null, version: null,
                 tasks: [], server_today: null, seen: false, chemstation: {} };
```

After the line `        const dayChanged = !!(state.server_today && today && today !== state.server_today);` add
```js
        // v9 lane U: the ChemStation summary per instrument (cs_status.live_summary); absent keeps the last
        const chemstation = response.chemstation && typeof response.chemstation === 'object' && !Array.isArray(response.chemstation)
            ? JSON.parse(JSON.stringify(response.chemstation)) : (state.chemstation || {});
```

Replace
```js
            || !_same(state.tasks || [], tasks) || dayChanged;
        const next = { cursor: response.cursor, agents, notifications_unread: unread, hub,
                       version, tasks, server_today: today, seen: true };
```
with
```js
            || !_same(state.tasks || [], tasks) || dayChanged || !_same(state.chemstation || {}, chemstation);
        const next = { cursor: response.cursor, agents, notifications_unread: unread, hub,
                       version, tasks, server_today: today, seen: true, chemstation };
```

In `createPoller`'s returned object, after `            serverToday: () => state.server_today,` add
```js
            chemstation: () => JSON.parse(JSON.stringify(state.chemstation || {})),
```

and in `const api = {`, replace `        serverToday: () => page.serverToday(), agentAge, agentLive, LIVE_SECONDS,` with
```js
        serverToday: () => page.serverToday(), chemstation: () => page.chemstation(), agentAge, agentLive, LIVE_SECONDS,
```

Add to the file's header comment, after the `serverToday()` paragraph:
```js
     chemstation()         v9: /api/live's ChemStation summary per instrument
                           ({iid: {state, since, sequence_id, gate_reason, eta,
                           qc_only}}, a copy); its change counts as a change.
```

In `templates/_layout.html` bump `live.js` from `?v=6` to `?v=7`.

- [ ] **Step 4: The instrument page's links.** In `templates/instrument_detail.html`, replace
```html
  <a class="btn btn-ghost btn-sm" id="open-guide" href="/setup?instrument={{ instrument_id|urlencode }}">Open the setup guide</a>
```
with
```html
  <a class="btn btn-ghost btn-sm" id="open-guide" href="/setup?instrument={{ instrument_id|urlencode }}">Open the setup guide</a>
  <a class="btn btn-sm" id="open-run" data-testid="open-run" href="/instruments/{{ instrument_id|urlencode }}/run">Run</a>
  <a class="btn btn-ghost btn-sm" id="open-run-setup" data-testid="open-run-setup" href="/instruments/{{ instrument_id|urlencode }}/run-setup">Run setup</a>
```
and in its `{% block scripts %}`, replace `<script src="{{ url_for('static', filename='js/instrument_detail.js') }}?v=6"></script>` with
```html
<script src="{{ url_for('static', filename='js/sequence_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_setup_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/instrument_detail.js') }}?v=7"></script>
```

In `static/js/instrument_detail.js`, after the line `    const IID = document.getElementById('main').dataset.instrument;` add
```js
    const RS = window.GCRunSetupLogic;

    // v9 lane U: "Run setup · 6 of 10" (GET /api/instruments/<id>/run-setup)
    async function loadRunSetup(background) {
        if (!RS) return;
        const r = await S.getJSON('/api/instruments/' + enc(IID) + '/run-setup', background === true);
        if (r.status === 200 && r.body) $('open-run-setup').textContent = RS.navText(RS.fromChecklist(r.body, Date.now()));
    }
```
and replace the end of `load()`:
```js
        render(bg);
    }

    async function loadSetup() {
```
with
```js
        render(bg);
        loadRunSetup(bg);
    }

    async function loadSetup() {
```

- [ ] **Step 5: The cards' run line.** In `static/js/instruments_home.js`, after the line `    const enc = encodeURIComponent;` add
```js
    const RV = window.GCRunView;

    // v9 lane U: a GC's run line, from /api/live's ChemStation summary (GCLive.chemstation())
    function runText(id) {
        const all = window.GCLive && typeof window.GCLive.chemstation === 'function' ? window.GCLive.chemstation() : {};
        return RV ? RV.cardText(all[id], Date.now()) : '';
    }
```
in `card(inst)`, insert right before the line `            h('div', { className: 'setup-row' },`:
```js
            h('div', { className: 'run-row', 'data-testid': 'card-run' },
                h('span', { 'data-role': 'card-run-text', text: runText(inst.id) }),
                h('a', { className: 'link', href: '/instruments/' + enc(inst.id) + '/run', text: 'Run page' })),
```
and in `tick()`, after the line `            if (since && st.since) since.textContent = st.since;` add
```js
            const run = el.querySelector('[data-role="card-run-text"]');
            if (run) run.textContent = runText(inst.id);
```

In `templates/instruments_home.html`, replace `<script src="{{ url_for('static', filename='js/instruments_home.js') }}?v=4"></script>` with
```html
<script src="{{ url_for('static', filename='js/sequence_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_setup_logic.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/run_view.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/instruments_home.js') }}?v=5"></script>
```

Append to `static/css/gc_pages.css`:
```css
/* v9 lane U: an instrument card's run line; above the card's whole-card link */
.inst-card .run-row { position: relative; z-index: 1; display: flex; justify-content: space-between; align-items: baseline; gap: var(--s2); font-size: var(--fs-xs); color: var(--text-muted); }
.inst-card .run-row span { min-width: 0; overflow-wrap: anywhere; }
```
and bump every template's `gc_pages.css` link to `?v=4`:

```bash
python - <<'PY'
import re, pathlib
for p in pathlib.Path("templates").glob("*.html"):
    t = p.read_text(encoding="utf-8")
    n = re.sub(r"(css/gc_pages\.css'\) \}\}\?v=)\d+", r"\g<1>4", t)
    if n != t:
        p.write_text(n, encoding="utf-8")
        print("bumped", p)
PY
```

- [ ] **Step 6: Run the tests.**

Run: `node tests/js/run.js`
Expected: every file PASS; exit 0.
Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_ui_setup_pages_smoke.py tests/test_ui_live_smoke.py tests/test_release_package.py -q`
Expected: passed (the new links and run line; the instrument pages' own smoke and the live smoke unchanged; every asset a template loads ships).

- [ ] **Step 7: Commit.**

```bash
git add static/js/live.js tests/js/live.test.js templates/_layout.html templates/instrument_detail.html static/js/instrument_detail.js templates/instruments_home.html static/js/instruments_home.js static/css/gc_pages.css templates/*.html tests/test_ui_run_smoke.py
git commit -m "v9 U: Run and Run setup · N of 10 on the instrument page, the cards' run line, GCLive.chemstation()

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U9: The Calibration page opens a CAL run (`&sample=<id>`)

**Files:** Modify `static/js/calibration.js`, `tests/js/calibration.test.js`, `templates/calibration.html`, `static/css/calibration.css`, `tests/test_ui_run_smoke.py`.

- [ ] **Step 1: Write the failing tests.** In `tests/js/calibration.test.js`, add before its last line (`};`):

```js
    // v9 lane U: /calibration?instrument=<id>&sample=<id> names the CAL run and offers
    // "Use this run" unless it already is the GC's calibration run (the QC view's `calibration`)
    const meta = { sample_id: 502, instrument: 'gc3', lab_id: 'D2887 Cal Std', injection_datetime: '2026-12-01 13:42:00' };
    t.eq(C.preselect(meta, { sample_id: 502 }, 'gc3', 'GC-3'),
        { mode: 'current', text: "CAL run D2887 Cal Std (2026-12-01 13:42) is GC-3's calibration run: assign its peaks and save." });
    t.eq(C.preselect(meta, { sample_id: 501 }, 'gc3', 'GC-3').mode, 'offer');
    t.eq(C.preselect(meta, null, 'gc3', 'GC-3'),
        { mode: 'offer', text: "CAL run D2887 Cal Std (2026-12-01 13:42) is not GC-3's calibration run yet. Use it to assign its peaks " +
                               "here: its peak assignments start empty, and until you save, GC-3's new results wait for a calibration." });
    t.eq(C.preselect(Object.assign({}, meta, { instrument: 'gc1' }), null, 'gc3', 'GC-3'),
        { mode: 'other', text: 'CAL run D2887 Cal Std (2026-12-01 13:42) was received from gc1, not GC-3: a calibration must come from the same GC.' });
    t.eq(C.preselect(null, null, 'gc3', 'GC-3'), { mode: 'missing', text: 'That run is not in the hub.' });
    t.eq(C.sampleParam('?instrument=gc3&sample=502'), 502);
    t.eq(C.sampleParam('?instrument=gc3&sample=5x'), null);
    t.eq(C.sampleParam('?instrument=gc3'), null);
```

and append to `tests/test_ui_run_smoke.py`:

```python
def test_calibration_opens_a_cal_run(hub):
    """The QC card's Open: the Calibration page names the run and offers to use it.
    (The fixture's CAL runs are result-only, so Use is not pressed here: the
    route's own refusal is tested by lane H's and the instrument page's tests.)"""
    drv, port, demo, _pw = hub
    sid = demo.samples["gc3-cal1"]
    _open(drv, port, f"/calibration?instrument=gc3&sample={sid}")
    assert _wait(lambda: not _js(drv, "return document.getElementById('cal-run').hidden;"))
    assert _text(drv, "cal-run").startswith("CAL run D2887 Cal Std (")
    if "is not GC-3's calibration run yet" in _text(drv, "cal-run"):
        assert _js(drv, "return document.getElementById('cal-run-use').hidden;") is False
    # without &sample= the page is as it was
    _open(drv, port, "/calibration?instrument=gc3")
    time.sleep(0.5)
    assert _js(drv, "return document.getElementById('cal-run').hidden;") is True
```

- [ ] **Step 2: Run them and see them fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./calibration.test.js` with `C.preselect is not a function`.
Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q -k calibration`
Expected: FAIL: there is no `#cal-run` on the page (`Cannot read properties of null`).

- [ ] **Step 3: Implement.** In `static/js/calibration.js`, add these two functions right before the line `    const pure = { RT_TOL, priorFromAssignments, matchChoices, bpFor, assignmentsFor, choiceOptions,`:

```js
    /** v9 lane U: ?sample=<id> -> the sample id, or null. */
    function sampleParam(search) {
        const raw = new URLSearchParams(search || '').get('sample');
        return raw && /^\d{1,18}$/.test(raw) ? parseInt(raw, 10) : null;
    }

    /** v9 lane U: the line for a CAL run opened from the run page's QC card.
        meta = GET /api/samples/<id>/metadata; calibration = the QC view's
        `calibration` ({sample_id}) or null when unknown. */
    function preselect(meta, calibration, instrumentId, gcName) {
        if (!meta) return { mode: 'missing', text: 'That run is not in the hub.' };
        const when = meta.injection_datetime ? ' (' + String(meta.injection_datetime).slice(0, 16).replace('T', ' ') + ')' : '';
        const what = 'CAL run ' + meta.lab_id + when;
        if (meta.instrument !== instrumentId) {
            return { mode: 'other', text: what + ' was received from ' + meta.instrument + ', not ' + gcName + ': a calibration must come from the same GC.' };
        }
        if (calibration && calibration.sample_id === meta.sample_id) {
            return { mode: 'current', text: what + ' is ' + gcName + "'s calibration run: assign its peaks and save." };
        }
        return { mode: 'offer', text: what + ' is not ' + gcName + "'s calibration run yet. Use it to assign its peaks here: its peak " +
                                      'assignments start empty, and until you save, ' + gcName + "'s new results wait for a calibration." };
    }

```

replace
```js
    const pure = { RT_TOL, priorFromAssignments, matchChoices, bpFor, assignmentsFor, choiceOptions,
                   savedText, counts };
```
with
```js
    const pure = { RT_TOL, priorFromAssignments, matchChoices, bpFor, assignmentsFor, choiceOptions,
                   savedText, counts, sampleParam, preselect };
```

add these two functions right before the line `    function init() {`:

```js
    // v9 lane U: /calibration?instrument=<id>&sample=<id> (the run page's QC card, "Open")
    async function preselectRun(sid) {
        const json = (path) => fetch(path, { headers: { Accept: 'application/json' } }).then(r => root.GCSession.readJson(r));
        const [meta, qc] = await Promise.all([json('/api/samples/' + sid + '/metadata'),
                                              json('/api/instruments/' + encodeURIComponent(INSTRUMENT) + '/qc')]);
        const cal = qc.status === 200 && qc.body && qc.body.calibration && typeof qc.body.calibration === 'object' ? qc.body.calibration : null;
        const p = preselect(meta.status === 200 ? meta.body : null, cal, INSTRUMENT, $('crumb-inst').textContent || INSTRUMENT);
        $('cal-run').hidden = false;
        $('cal-run-text').textContent = p.text;
        $('cal-run-use').hidden = p.mode !== 'offer';
        $('cal-run-use').onclick = () => useRun(sid);
    }

    async function useRun(sid) {
        const r = await root.GCShell.adminPost('/api/admin/instruments/' + encodeURIComponent(INSTRUMENT) + '/calibration-cdf', { sample_id: sid });
        if (!r || r.status !== 200) return;
        $('cal-run-use').hidden = true;
        $('cal-run-text').textContent = 'This CAL run is ' + ($('crumb-inst').textContent || INSTRUMENT) +
            "'s calibration run now: assign its peaks, then Save calibration.";
        load();
    }

```

and in `init()`, replace
```js
        loadInstruments();
        load();
```
with
```js
        loadInstruments();
        load();
        const sid = sampleParam(location.search);
        if (sid !== null) preselectRun(sid);
```

In `templates/calibration.html`, insert right before the line `  <div class="cal-grid">`:
```html
  <div class="cal-run" id="cal-run" data-testid="cal-run" role="status" hidden>
    <span id="cal-run-text"></span>
    <button type="button" class="btn btn-sm" id="cal-run-use" data-testid="cal-run-use" hidden>Use this run</button>
  </div>
```
bump `calibration.css` to `?v=2` and `calibration.js` to `?v=3` there, and append to `static/css/calibration.css`:
```css
/* v9 lane U: a CAL run opened from the run page (?sample=) */
.cal-run { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); padding: var(--s2) var(--s3);
    border-radius: var(--radius-md); background: var(--bg-sunken); color: var(--text); font-size: var(--fs-sm); }
.cal-run span { flex: 1 1 320px; min-width: 0; overflow-wrap: anywhere; }
```

(`$('cal-run-use').onclick = …` is a property set from script, not an inline handler in a template; `tests/test_ui_v31_static.py` checks templates for `on…=` attributes only.)

- [ ] **Step 4: Run the tests.**

Run: `node tests/js/run.js`
Expected: every file PASS.
Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_ui_shell_admin_smoke.py tests/test_ui_contrast.py -q -k "calibration or contrast"`
Expected: passed (the preselect; the Calibration page's save with one unlock unchanged; `calibration.css` on checked tokens).

- [ ] **Step 5: Commit.**

```bash
git add static/js/calibration.js tests/js/calibration.test.js templates/calibration.html static/css/calibration.css tests/test_ui_run_smoke.py
git commit -m "v9 U: the Calibration page opens a CAL run from the QC card (&sample=)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task U10: Every run page in both themes at 1366×768, 1440×900 and 390 px

**Files:** Modify `tests/test_ui_run_smoke.py` (and, only if a check fails, `static/css/run.css`).

- [ ] **Step 1: Write the sweep.** Append to `tests/test_ui_run_smoke.py`:

```python
SWEEP = [("idle", "/instruments/gc1/run"), ("running", "/instruments/gc2/run"), ("qc-only", "/instruments/gc3/run"),
         ("run-setup", "/instruments/gc2/run-setup"), ("alerts", "/settings#alerts")]


def _ready(drv, path, where):
    if path.endswith("/run"):
        assert _run_ready(drv), where
    elif path.endswith("/run-setup"):
        assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-item]').length;") == 10), where
    else:
        assert _wait(lambda: (_text(drv, "alerts-status") or "Checking…") != "Checking…"), where
        _js(drv, "document.getElementById('alerts').scrollIntoView();")


def test_every_run_page_in_both_themes_at_three_sizes(hub):
    """AA on every visible text, no sideways scroll, nothing under the version
    badge, the shell (rail at 1366, full sidebar at 1440, the drawer at 390):
    the run page idle, running and QC only, run setup, Settings → Alerts, and
    the builder sheet open over the run page."""
    drv, port, demo, _pw = hub
    for theme in THEMES:
        for size in DESKTOP + [PHONE]:
            for name, path in SWEEP:
                where = (name, theme, size)
                _open(drv, port, path, theme, size)
                _ready(drv, path, where)
                time.sleep(0.4)                                     # lists, tray and fonts settled
                _frame(drv, theme, size, where)
                _shot(drv, f"{name}-{size[0]}-{theme}.png")
            # the builder, open over GC-1's run page
            _open(drv, port, "/instruments/gc1/run", theme, size)
            assert _run_ready(drv)
            click_when_ready(drv, "[data-testid=new-sequence]")
            assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
            assert _wait(lambda: _js(drv, "return document.querySelectorAll('#b-rows tr[data-i]').length;") >= 2)
            time.sleep(0.3)
            where = ("builder", theme, size)
            assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), where
            assert _js(drv, "const b = document.getElementById('builder'); return b.scrollWidth <= b.clientWidth + 1;"), where
            assert _js(drv, "const b = document.getElementById('builder').getBoundingClientRect();"
                            "return b.left >= 0 && b.right <= window.innerWidth + 1;"), where
            assert _js(drv, CONTRAST_JS) == [], where
            _shot(drv, f"builder-{size[0]}-{theme}.png")
            _js(drv, "document.getElementById('b-close').click();")
            assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))
    assert _page_errors(drv) == []
```

- [ ] **Step 2: Run it.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q -k three_sizes`
Expected: PASS. If a check names an element, fix `static/css/run.css` only (a token that fails AA is never the fix: pick a checked pair from `tests/test_ui_contrast.py`, or add a pair there and prove it in both themes), then run the whole file again.

- [ ] **Step 3: The whole lane, once.**

Run: `set -o pipefail; node tests/js/run.js && python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py tests/test_run_views_shape.py tests/test_ui_contrast.py tests/test_ui_v31_static.py tests/test_ui_shell_pages.py tests/test_route_fates.py tests/test_release_package.py tests/test_results_settings_pages.py -q`
Expected: every node file PASS; pytest passed.

- [ ] **Step 4: Commit.**

```bash
git add tests/test_ui_run_smoke.py static/css/run.css
git commit -m "v9 U: every run page and the builder in both themes at 1366, 1440 and 390 px

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Lane done when

```bash
set -o pipefail
node tests/js/run.js                                                     # every file PASS (alerts_settings, live, calibration, settings_logic included)
python -m pytest -p no:cacheprovider tests/test_run_views_shape.py -q    # lane H's answers carry every field the pages read
python -m pytest -p no:cacheprovider tests/test_ui_run_smoke.py -q       # 10 passed: states, lease, builder, add runs, run setup, ChemStation's name, alerts, links, calibration, sweep
python -m pytest -p no:cacheprovider tests/test_ui_contrast.py tests/test_ui_v31_static.py tests/test_ui_shell_pages.py \
    tests/test_route_fates.py tests/test_release_package.py tests/test_results_settings_pages.py \
    tests/test_ui_setup_pages_smoke.py tests/test_ui_results_settings_smoke.py tests/test_ui_mobile_smoke.py \
    tests/test_ui_shell_admin_smoke.py tests/test_ui_live_smoke.py -q    # nothing the lane touched regressed
git log --oneline feat/chemstation-bridge.. | grep -c "v9 U:"            # 10
```

## Contract notes added while planning (for the integration critic)

- **The sidebar's run-setup count is dropped from v9.0.0** (coordinator; contract note 12): no work in this lane.
- **The run page's gate note shows "Paused …, Resume" whenever the sequence is paused**, even when the gate's first reason is another hold (on a hub whose control is off, `control-off` comes before `paused` in §10's order): the person who paused needs the way out first. Every other state shows the gate's own sentence.
- **Pause and resume bodies are `{}`.** Master §6's `pause(…, reason)` is filled by lane H's route (a person's pause); if lane H's route requires a `reason`, send `{"reason": "person"}` from `run_page.js` and add `person` to `GCRunView.pauseReasonText` (it already words it "paused by hand").
- **Chrome logs every 4xx answer as a console error.** The smoke asks for three (a refused start, a refused setting, LabVision unreachable) and the QR CDN may be offline; `_page_errors` names exactly those, every other console error still fails a test.

## Self-review (against spec §13, §14, §16 and the mockups)

- **§16 run page:** the top bar (GC, state pill, QC-only pill, the running run, ETA, Pause after this run / Resume / Cancel / Abort) is the page's own `run-bar` card, as in the mockup (the shell's top bar keeps the crumbs and "Run setup · N of 10", so nothing overflows at 1366 once the unlock chip shows); the tray over the timeline with the run list beside (layout C); verdicts and the resolve actions on runs that need a person; the QC-only banner and "Get GC-2 back to green" card with the calibrate loop (Run calibration, Blank first, CAL rows with Open, "GC-2's calibration now"), QC × N (1–10), End QC only and resume / stay paused (only when the newest batch all passed), Add a blank / test run; the samples before the failed QC with Put back and Choose…; idle shows the GC's live state and New sequence or Open the draft. QC only can also be started by a person (with a reason). Abort waits for phase 0 with the reason in its tooltip.
- **§13:** every vial state (empty, loaded and waiting, blank dashed, QC thick, CAL double, injecting now pulsing, done, ran before a failed QC amber, failed QC red, waiting in QC only dashed amber, two runs one vial in the builder) plus "needs a person"; hovering a run row lights its vial and its block; the timeline's "now → next QC → last run ends"; ETA "on hold, was ~…" while held, continuing while waiting for a QC.
- **§16 builder:** run order and the scan box in one panel; Upload CSV; From LabVision (a drawer with a date); vial cells (pin by typing, clear to unpin); + to insert below (the dashed "New rows go here" line and "Back to the end"), × to remove, drag (and arrow keys) to reorder; the tray beside with hover highlight; the duration and "done ~… if started now"; Check & start; Discard; drafts saved on the server as they change once unlocked, a tab copy until then; add runs to a started sequence on its frozen tray.
- **§14 run setup:** ten items in order with what each needs, who does it, its state (done, current, blocked, waiting), "6 of 10 done · next: …", the progress bar, the lock pill; items 1, 2 ("Use '<ChemStation's name>'" when the names differ), 4 (with "ChemStation's name for this GC"), 5, 7, 9 and 10 can be acted on here; the trial needs 1–8, has a typed GC name and "someone is at the PC", counts down and can be ended; the switch is locked until 1–9 are done and asks before turning on.
- **§12 Settings → Alerts:** server, topic (generated by the hub), optional token (kept, replaced or removed, never shown), a toggle per event with its priority, the subscribe link and QR code, Send test (enabled once a topic exists).
- **§16 other pages:** the instrument page links Run and "Run setup · N of 10"; each instrument card has its run line and a link to its run page; the Calibration page opens a CAL run with `&sample=`.
- **D17:** the lease banner, "may run on its own" and "ran while the hub was unreachable" marks, Remove/Move disabled on leased runs with the reason, `leased` refusals in words.
- **Ryan's rules:** every state has a way out (the gate note's button, the row's actions, the idle card's New sequence and its "finish run setup" link, LabVision's failure says what to do instead); one global status stays the shell's; the version badge is untouched and nothing sits under it; every server or agent string is set with `textContent` (no HTML sinks: `tests/test_ui_v31_static.py` holds all new scripts); one admin unlock per page.

## Critic brief

You review lane U blind: you get the diff (templates `run.html`, `run_setup.html`, `_confirm_dialog.html`, `settings.html`, `instrument_detail.html`, `instruments_home.html`, `calibration.html`; scripts `run_page.js`, `sequence_builder.js`, `run_setup_page.js`, `alerts_settings.js`, `confirm_dialog.js`, and the edits to `live.js`, `instrument_detail.js`, `instruments_home.js`, `calibration.js`, `settings_logic.js`; `run.css` and the edits to `settings.css`, `gc_pages.css`, `calibration.css`; `sequences_api.py`'s methods route; the tests), the master plan's §6–§7, lane H's "Answers lane H serves", lane J's module APIs, the spec (§7, §10–§14, §16, rev 3 D17) and the four mockups. Not the builder's summary. Answer each with a line of code or a test name:

1. Is any server or agent string ever put into the page as HTML (`innerHTML`, `insertAdjacentHTML`, `outerHTML`, a template literal into markup)? Is the QR drawn without one?
2. Does every admin action go through `GCShell.adminPost` (one unlock per page), never a password box or `window.prompt`? Do typed confirms (cancel, abort, trial) refuse to proceed until the GC's name is typed?
3. Can a person pass a QC by hand anywhere? Can End QC only be pressed before the newest batch all passed?
4. Does every hold the gate can answer have a way out on the run page (spec §10)? Find one that doesn't.
5. Does a refusal (409) show where the person acted, in plain words, and stay until the next action? D17's `leased`?
6. Are vials frozen in "Add runs" (a new run never takes a vial the sequence used)? Does the builder ever send a vial for an unpinned row?
7. Does a live update ever wipe what a person is typing (builder, run setup items 4 and 5) or a focused button?
8. Are all colours checked tokens (no literal colours), and is every text pair in `tests/test_ui_contrast.py`? Run the sweep: both themes, 1366, 1440 and 390 px, the builder open.
9. Do the pages read only lane J's adapters for field names (grep the scripts for `.body.` reads outside `load()` hand-offs)? Does the seam test pin every field they use?
10. Could any test reach ntfy.sh, LEM, LabVision or LabCore for real?
