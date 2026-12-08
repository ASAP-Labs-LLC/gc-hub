"""Lane H test helpers (not a conftest: see tests/pipeline/pipeline_helpers.py
for why). ``cshub`` is a hub data folder with gc1, gc2 (GC-2, on LEM machine
UID2) and gc3 (disabled), a token for each, and GC_DATA_DIR pointing at it.
``CsHub.ready()`` makes every control item (1, 2, 3, 5, 8) pass for real and
turns the hub switch on: it is also what an end-to-end test must seed.

v9.0.1: ``cshub`` lifts the bridge lock (``cs_rules.BRIDGE_LOCKED``) for the
test, so these tests keep covering the remote-control path for when a later
release unlocks it; ``test_bridge_lock.py`` puts the lock back and tests it."""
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
# A GC whose phase 0 is done: its PC confirmed how to set the vial and abort a
# run (integration review: the switch, tick 9, the trial and the gate need it).
OK_BLOCK = {"bridge": "ok", "service": "GC2", "cp_status": "READY", "acq_status": "STANDBY",
            "acq_status_since": "2026-12-01T09:00:00", "method_on": 0, "sequence_on": 0,
            "method": METHOD, "data_file": None, "sample": None, "inst_name": "GC-2",
            "control_enabled": True, "run": None, "abort_supported": True,
            "vial_supported": True, "polled_at": "2026-12-01T09:00:05"}
# The same GC while phase 0 is open (what v9.0.0's agent reports).
PHASE0_BLOCK = dict(OK_BLOCK, abort_supported=False, vial_supported=False)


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


def device(n: int = 1, host: str = "fcm.googleapis.com") -> dict:
    """v9.3: a browser's push subscription (``PushSubscription.toJSON()``)
    with real P-256 keys, on an allowed push service that is never reached in
    tests (GC_PUSH_OFFLINE; the Sender's ``deliver`` is a fake wherever one
    is checked)."""
    import push
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": f"https://{host}/fcm/send/device-{n}",
            "keys": {"p256dh": push.b64url(pub), "auth": push.b64url(b"0123456789abcdef")}}


def set_admin_password(db, monkeypatch) -> str:
    monkeypatch.setattr(admin_auth, "ITERATIONS", 1000)        # speed only
    store.settings_kv.set(admin_auth.KEY, admin_auth._encode(PW), db=db)
    admin_auth.reset_throttle()
    return PW


@pytest.fixture()
def cshub(tmp_path, monkeypatch):
    import cs_rules
    import distill
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", False)        # see the module docstring
    distill._CAL_CACHE.clear()
    h = CsHub(tmp_path)
    monkeypatch.setenv("GC_DATA_DIR", str(h.data))
    for name, reset in (("qc_check", "reset_cache"), ("cs_status", "reset_live"),
                        ("sequences", "reset_progress"), ("sequences", "reset_stages"),
                        ("labvision", "reset_cache")):
        mod = sys.modules.get(name)
        if mod is not None and hasattr(mod, reset):
            getattr(mod, reset)()
    yield h
    distill._CAL_CACHE.clear()
