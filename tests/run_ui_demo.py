"""A hub data folder for the v9 run pages (lane U's Selenium smoke and the
view-shape seam test): ``ui_setup_demo.build`` (GC-1 checked in, GC-2 set
up) plus ChemStation facts and three run states, written through
``cs_store`` (master plan §4) before the hub boots.

* ``gc1`` (GC-1): idle. Bridge saved on (a v9.0.0 row; v9.0.1's lock reads
  it off), a fresh ``chemstation`` block (STANDBY, SIMDISB.M), two methods in its inventory, no sequence and no draft. LEM's
  last answer for its machine (the stored "last good" limits) names AF26 as
  its QC sample, so the builder's QC row is LEM's name, not a made-up one.
* ``gc2`` (GC-2): a running sequence of 40 runs: Blank and AF26 first (AF26
  passed), runs 3-8 ended, run 9 injecting (started 12 minutes ago), runs
  10-40 waiting, AF26 again at runs 12, 24 and 40.
* ``gc3`` (GC-3): QC only after AF26 failed its 90% cut at run 12: runs 3-11
  ran before it, two CAL runs, a batch of three AF26 runs (two passed, the
  third injecting), customer samples waiting. ChemStation calls it "GC 3"
  (``_InstName$``), not "GC-3", so run setup item 2 offers "Use 'GC 3'".

Nothing here turns alerts on for a device (lane U contract note 7). Not a test module;
needs numpy, netCDF4, scipy (like hub_boot).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cs_settings
import cs_store
import qc_check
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
    """Saved with the bridge on, as v9.0.0 stored it: written as-is, because
    v9.0.1's bridge lock refuses to save it (the hub reads such a row as off)."""
    row = dict(cs_settings.DEFAULTS, bridge_enabled=True, default_method=SIMDIS, cal_name=CAL)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            conn.execute("UPDATE instruments SET cs_settings=? WHERE id=?",
                         (json.dumps(row, sort_keys=True), iid))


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
                                         at=_utc(t0 + 11 * CYCLE + timedelta(minutes=17)), db=demo.db)
    # ChemStation's own name for GC-3 differs from its display name: run setup item 2 offers "Use 'GC 3'"
    cs_store.agent_cs.record("gc3", _block("GC-3", "RUN", now, run={"id": ids[16], "state": "running"},
                                           sample=QC, inst_name="GC 3"), _utc(now), db=demo.db)


LEM_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "chemstation" / "lem_machines_2026-12-01.json"


def _lem_last_good(db, uid: str, now: datetime) -> None:
    """LEM's stored last answer for a machine (the QC view's ``limits``): the
    fixture's Agilent GC 2 entry under this machine's uid. Tests never reach LEM."""
    machines = json.loads(LEM_FIXTURE.read_text(encoding="utf-8"))["machines"]
    entry = dict(next(m for m in machines if m["machine_uid"] == "3afa991a66e9"), machine_uid=uid)
    store.settings_kv.set(qc_check.LIMITS_KEY.format(uid=uid),
                          json.dumps({"machine": entry, "fetched_at": _utc(now)}), db=db)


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
    _lem_last_good(db, "gc1-agilent-7890b", demo.now)
    _gc2(demo)
    _gc3(demo)
    return demo
