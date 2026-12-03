"""Admin · Server > Roll back: the two routes (spec D18, plan §9b).

The Blueprint on a bare Flask app (never ``import app``) with the admin
password set up, the app's hooks replaced by recorders, the watcher thread
captured instead of started, and its ``sleep`` playing the updater.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
sys.path.insert(0, str(TESTS))

flask = pytest.importorskip("flask")
pytest.importorskip("netCDF4")

import admin_auth  # noqa: E402
import rollback_api  # noqa: E402
import rollback_request  # noqa: E402
import store  # noqa: E402
import version  # noqa: E402

PW = "rollback-admin-pw"
JSON = {"Content-Type": "application/json"}


class Hooks:
    def __init__(self):
        self.calls, self.threads = [], []
        self.claimed = False
        self.busy, self.blocked, self.sequences = [], [], []
        self.updater = None              # fn(data) run on the watcher's 2nd sleep
        self.on_claim = None             # fn() run as the restart is claimed
        self.sleeps = 0

    def claim(self):
        self.calls.append("claim")
        if self.claimed:
            return False
        self.claimed = True
        if self.on_claim:
            self.on_claim()
        return True

    def release(self):
        self.calls.append("release")
        self.claimed = False

    def sleep(self, seconds):
        self.sleeps += 1
        if self.sleeps == 2 and self.updater:
            self.updater(self.data)

    def wire(self, data):
        self.data = data
        rollback_api.configure(
            claim_restart=self.claim, release_restart=self.release,
            on_taken=lambda: self.calls.append("stop hub"),
            restart=lambda reason: self.calls.append(f"restart: {reason}"),
            busy=lambda: list(self.busy), blocked=lambda: list(self.blocked),
            sequences=lambda: self.sequences, start_thread=self.threads.append,
            sleep=self.sleep)


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("GC_DATA_DIR", str(data))
    monkeypatch.setattr(version, "APP_VERSION", "v9.0.0")
    admin_auth.reset_throttle()
    db = admin_auth.hub_db()
    admin_auth.setup(PW, admin_auth.ensure_setup_code(db=db), db=db)
    hooks = Hooks()
    hooks.wire(data)
    app = flask.Flask("rollback_api_test")
    app.register_blueprint(rollback_api.bp)
    try:
        yield {"c": app.test_client(), "data": data, "hooks": hooks, "db": db}
    finally:
        rollback_api.reset()
        admin_auth.reset_throttle()


def _releases(data, *, current="v9.0.0", previous="v8.4.0", age=10.0, **extra):
    doc = {"current": current, "previous": previous, "installed": [current, "v8.4.0"],
           "held": [], "written_at": time.time() - age, "updater": 2, **extra}
    (data / "releases.json").write_text(json.dumps(doc), encoding="utf-8")


def _claim(data, dest, extra):
    """What updater._claim_marker does (the outcome always has its time)."""
    marker = data / "rollback-requested"
    doc = json.loads(marker.read_text(encoding="utf-8"))
    os.replace(marker, data / dest)
    stamp = "refused_at" if dest == "rollback-refused" else "accepted_at"
    (data / dest).write_text(json.dumps({**doc, stamp: time.time(), **extra}), encoding="utf-8")


def _get(env):
    r = env["c"].get("/api/admin/hub/rollback")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    return r.get_json()


def _post(env, body=None, **kw):
    b = {"password": PW, "confirm": "v8.4.0", **(body or {})}
    r = env["c"].post("/api/admin/hub/rollback", data=json.dumps(b), headers=JSON, **kw)
    return r.status_code, r.get_json(silent=True)


# ── GET ──────────────────────────────────────────────────────────────────

def test_get_without_the_updaters_file(env):
    got = _get(env)
    assert got["current"] == "v9.0.0" and got["target"] is None
    assert got["reason"] == rollback_request.NO_UPDATER
    assert (got["pending"], got["outcome"], got["last_rollback"]) == (False, None, None)
    assert got["busy"] == [] and got["blocked"] == [] and got["sequences"] == []
    assert got["pid"] == os.getpid()


def test_get_names_the_target_busy_work_and_running_sequences(env):
    _releases(env["data"])
    env["hooks"].busy = ["an admin job (load-folder) is running"]
    env["hooks"].sequences = [{"instrument": "gc2", "name": "GC-2", "state": "running"}]
    got = _get(env)
    assert (got["target"], got["reason"]) == ("v8.4.0", None)
    assert got["busy"] == ["an admin job (load-folder) is running"]
    assert got["sequences"] == [{"instrument": "gc2", "name": "GC-2", "state": "running"}]


def test_get_shows_a_recent_last_rollback_only(env):
    _releases(env["data"], last_rollback={"from": "v9.0.0", "to": "v8.4.0", "by": "x",
                                          "at": time.time() - 60, "ok": False})
    assert _get(env)["last_rollback"] == {"from": "v9.0.0", "to": "v8.4.0", "ok": False}
    _releases(env["data"], last_rollback={"from": "v9.0.0", "to": "v8.4.0", "by": "x",
                                          "at": time.time() - 7200, "ok": False})
    assert _get(env)["last_rollback"] is None


# ── POST refusals ────────────────────────────────────────────────────────

def test_post_needs_the_admin_password(env):
    _releases(env["data"])
    code, body = _post(env, {"password": "wrong"})
    assert code == 403
    assert not (env["data"] / "rollback-requested").exists()


@pytest.mark.parametrize("setup,reason", [
    (lambda d: None, rollback_request.NO_UPDATER),
    (lambda d: _releases(d, age=600), rollback_request.STALE),
    (lambda d: _releases(d, previous=None), rollback_request.NO_PREVIOUS),
    (lambda d: _releases(d, current="v9.0.1"), "The server's updater says v9.0.1 is running"),
    (lambda d: _releases(d, previous="v9.1.0"), "The server's updater would go to v9.1.0"),
])
def test_post_409_when_not_available(env, setup, reason):
    setup(env["data"])
    code, body = _post(env)
    assert code == 409 and body["reason"] == "not-available"
    assert body["error"].startswith(reason)
    assert not (env["data"] / "rollback-requested").exists()
    assert env["hooks"].calls == []


def test_something_that_is_not_a_request_in_the_way_makes_roll_back_unavailable(env):
    _releases(env["data"])
    (env["data"] / "rollback-requested").mkdir()
    got = _get(env)
    assert (got["target"], got["pending"]) == (None, False)          # never "Waiting…"
    assert got["reason"] == rollback_request.STRAY_REQUEST
    code, body = _post(env)
    assert (code, body["reason"], body["error"]) == (409, "not-available",
                                                     rollback_request.STRAY_REQUEST)
    assert (env["data"] / "rollback-requested").is_dir() and env["hooks"].calls == []


@pytest.mark.parametrize("typed", ["v8.4.0", "8.4.0", "V8.4.0", " v8.4.0 "])
def test_post_accepts_the_version_typed_any_of_these_ways(env, typed):
    _releases(env["data"])
    code, body = _post(env, {"confirm": typed})
    assert (code, body) == (202, {"state": "requested", "target": "v8.4.0"})


@pytest.mark.parametrize("typed", ["8.4", "v8.4.1", "v9.0.0", "", None, 840])
def test_post_400_when_the_confirmation_is_wrong(env, typed):
    _releases(env["data"])
    code, body = _post(env, {"confirm": typed})
    assert code == 400 and body == {"error": "Type v8.4.0 to confirm.", "reason": "confirm"}
    assert not (env["data"] / "rollback-requested").exists()


def test_post_409_while_busy_unless_forced(env):
    _releases(env["data"])
    env["hooks"].busy = ["a QBench upload is running (3 item(s) queued)"]
    code, body = _post(env)
    assert code == 409 and body["reason"] == "busy"
    assert body["busy"] == ["a QBench upload is running (3 item(s) queued)"]
    assert "Roll back anyway" in body["error"]
    assert not (env["data"] / "rollback-requested").exists()
    assert _post(env, {"force": True})[0] == 202


def test_post_409_during_a_purge_even_with_force(env):
    _releases(env["data"])
    env["hooks"].blocked = ["a purge of gc1 is running and cannot be interrupted"]
    code, body = _post(env, {"force": True})
    assert code == 409 and body["reason"] == "blocked"
    assert not (env["data"] / "rollback-requested").exists()


def test_a_purge_that_started_just_before_the_claim_still_refuses(env):
    """A purge started between the route's first check and its restart
    claim (once the claim is held no admin job can start): checked again
    after the claim, which is given back."""
    _releases(env["data"])
    purge = "a purge of gc1 is running and cannot be interrupted"
    env["hooks"].on_claim = lambda: env["hooks"].blocked.append(purge)
    code, body = _post(env, {"force": True})
    assert code == 409 and body["reason"] == "blocked" and body["blocked"] == [purge]
    assert not (env["data"] / "rollback-requested").exists()
    assert env["hooks"].calls == ["claim", "release"] and env["hooks"].threads == []
    assert _get(env)["pending"] is False


def test_post_409_while_a_restart_is_under_way(env):
    _releases(env["data"])
    env["hooks"].claimed = True
    code, body = _post(env)
    assert code == 409 and body["reason"] == "restarting"
    assert not (env["data"] / "rollback-requested").exists()


def test_post_409_when_one_is_already_pending(env):
    _releases(env["data"])
    assert _post(env)[0] == 202
    env["hooks"].claimed = False                 # even if the claim were free again
    code, body = _post(env)
    assert code == 409 and body["reason"] == "pending"
    assert _get(env)["pending"] is True


def test_an_active_sequence_does_not_block(env):
    _releases(env["data"])
    env["hooks"].sequences = [{"instrument": "gc2", "name": "GC-2", "state": "running"}]
    assert _post(env)[0] == 202


# ── 202 and the outcome ──────────────────────────────────────────────────

def test_202_writes_the_request_and_claims_the_restart(env):
    _releases(env["data"])
    code, body = _post(env)
    assert code == 202
    doc = json.loads((env["data"] / "rollback-requested").read_text(encoding="utf-8"))
    assert (doc["from"], doc["to"]) == ("v9.0.0", "v8.4.0")
    assert doc["by"] == "127.0.0.1" and abs(doc["at"] - time.time()) < 5
    assert env["hooks"].calls == ["claim"] and len(env["hooks"].threads) == 1


def test_refused_releases_the_restart_and_says_why(env):
    _releases(env["data"])
    _post(env)
    env["hooks"].updater = lambda d: _claim(d, "rollback-refused", {"why": "app is paused"})
    env["hooks"].threads[0]()
    got = _get(env)
    assert got["pending"] is False
    assert got["outcome"] == {"state": "refused", "to": "v8.4.0", "why": "app is paused"}
    assert env["hooks"].calls == ["claim", "release"]
    assert _post(env)[0] == 202                       # a new request may follow


def test_unanswered_is_withdrawn_and_releases_the_restart(env):
    _releases(env["data"])
    _post(env)
    env["hooks"].threads[0]()                         # nobody claims it
    got = _get(env)
    assert got["outcome"] == {"state": "unanswered", "to": "v8.4.0"}
    assert got["pending"] is False
    assert not (env["data"] / "rollback-requested").exists()
    assert env["hooks"].calls == ["claim", "release"]
    assert env["hooks"].sleeps == rollback_request._polls(rollback_request.PICKUP_SECONDS,
                                                          rollback_request.POLL_SECONDS)


def test_accepted_stops_the_hub_then_waits_to_be_stopped(env):
    _releases(env["data"])
    _post(env)
    env["hooks"].updater = lambda d: _claim(d, "rollback-accepted", {"accepted_at": time.time()})
    env["hooks"].threads[0]()
    got = _get(env)
    assert got["outcome"] == {"state": "accepted", "to": "v8.4.0"}
    assert got["pending"] is True                     # no second request in this process
    assert env["hooks"].calls == ["claim", "stop hub",
                                  "restart: rollback to v8.4.0 not carried out"]
    assert _post(env)[1]["reason"] == "pending"


def test_a_watcher_error_with_the_request_still_there_counts_as_unanswered(env, monkeypatch):
    _releases(env["data"])
    _post(env)

    def boom(*a, **k):
        raise RuntimeError("disk gone")
    monkeypatch.setattr(rollback_request, "await_rollback", boom)
    assert env["hooks"].threads[0]() == "unanswered"
    assert _get(env)["outcome"]["state"] == "unanswered"
    assert not (env["data"] / "rollback-requested").exists()
    assert env["hooks"].calls == ["claim", "release"]


def test_a_vanished_marker_without_an_answer_never_stops_the_hub(env):
    """Unknown is not "taken": the Worker and exporter keep running and the
    process stays; after the pickup deadline the page says no answer came
    and the restart claim is given back."""
    _releases(env["data"])
    _post(env)
    env["hooks"].updater = lambda d: (d / "rollback-requested").unlink()
    assert env["hooks"].threads[0]() == "unanswered"
    got = _get(env)
    assert got["outcome"] == {"state": "unanswered", "to": "v8.4.0"}
    assert got["pending"] is False
    assert env["hooks"].calls == ["claim", "release"]


def test_a_watcher_error_with_the_request_gone_is_not_taken_either(env, monkeypatch):
    _releases(env["data"])
    _post(env)
    (env["data"] / "rollback-requested").unlink()

    def boom(*a, **k):
        raise RuntimeError("disk gone")
    monkeypatch.setattr(rollback_request, "await_rollback", boom)
    assert env["hooks"].threads[0]() == "unanswered"
    assert env["hooks"].calls == ["claim", "release"]


# ── the sequences list (schema v5's table, read directly) ─────────────────

def test_active_sequences_before_schema_v5_is_empty(env):
    with store.connection(env["db"]) as conn:
        has = conn.execute("SELECT 1 FROM sqlite_master WHERE name='sequences'").fetchone()
    if has:
        pytest.skip("schema v5 is in: the table exists")
    assert rollback_api.active_sequences(env["db"]) == []


def test_active_sequences_lists_starting_running_and_paused(env):
    with store.connection(env["db"]) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS sequences(id INTEGER PRIMARY KEY, "
                     "instrument_id TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL)")
        conn.execute("INSERT INTO instruments(id, name) VALUES ('gc2', 'GC-2')")
        for iid, state in (("gc2", "running"), ("gc9", "paused"), ("gc2", "done"),
                           ("gc3", "draft"), ("gc4", "starting")):
            conn.execute("INSERT INTO sequences(instrument_id, state, created_at) "
                         "VALUES (?, ?, '2026-12-02T10:00:00+00:00')", (iid, state))
        conn.commit()
    assert rollback_api.active_sequences(env["db"]) == [
        {"instrument": "gc2", "name": "GC-2", "state": "running"},
        {"instrument": "gc4", "name": "gc4", "state": "starting"},
        {"instrument": "gc9", "name": "gc9", "state": "paused"}]


def test_active_sequences_is_none_when_the_store_cannot_be_read(tmp_path):
    (tmp_path / "gc.db").write_bytes(b"not a database" * 100)
    assert rollback_api.active_sequences(tmp_path / "gc.db") is None


# ── v9 lane W (review ruling 7): results waiting for approval ───────────────

def _held(db, n: int) -> None:
    import store as _store
    _store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=db)
    for i in range(n):
        sid = _store.samples.insert_received("gc2", f"26-{1180 + i}", f"2026-12-03 08:{i:02d}:00",
                                             "cdf", cdf_sha256=f"held-{i}", cdf_path=None,
                                             method_name="SIMDISB.M", status="final", db=db)
        _store.samples.update(sid, vetting_hold=1, db=db)


HELD = ("{n} results wait for approval (v8.4.0 has no vetting: they and every new result "
        "would go out unchecked)")


def test_results_waiting_for_approval_are_a_busy_reason(env):
    _releases(env["data"])
    assert _get(env)["busy"] == []
    _held(env["db"], 3)
    assert _get(env)["busy"] == [HELD.format(n=3)]
    code, body = _post(env)
    assert code == 409 and body["reason"] == "busy" and body["busy"] == [HELD.format(n=3)]
    assert not (env["data"] / "rollback-requested").exists()
    assert _post(env, {"force": True})[0] == 202                 # "Roll back anyway"


def test_one_result_waiting_reads_in_the_singular(env):
    _releases(env["data"])
    _held(env["db"], 1)
    assert _get(env)["busy"] == ["1 result waits for approval (v8.4.0 has no vetting: it and "
                                 "every new result would go out unchecked)"]


def test_a_rollback_to_a_version_with_vetting_is_not_held_up(env):
    _releases(env["data"], current="v9.0.1", previous="v9.0.0")
    version.APP_VERSION = "v9.0.1"
    _held(env["db"], 2)
    got = _get(env)
    assert got["target"] == "v9.0.0" and got["busy"] == [LOCK]     # v9.0.1: no held reason


# ── v9.0.1: v9.0.0 has no bridge lock, so rolling back to it needs "anyway" ──
LOCK = ("v9.0.0 has no bridge lock: anyone could turn the ChemStation bridge on from Run "
        "setup, and reading ChemStation crashed it on GC-2")


def test_a_rollback_to_v9_0_0_needs_roll_back_anyway(env):
    _releases(env["data"], current="v9.0.1", previous="v9.0.0")
    version.APP_VERSION = "v9.0.1"
    got = _get(env)
    assert got["target"] == "v9.0.0" and got["busy"] == [LOCK]
    code, body = _post(env, {"confirm": "v9.0.0"})
    assert code == 409 and body["reason"] == "busy" and body["busy"] == [LOCK]
    assert not (env["data"] / "rollback-requested").exists()
    assert _post(env, {"confirm": "v9.0.0", "force": True})[0] == 202   # an emergency still can


@pytest.mark.parametrize("target, reason", [
    ("v9.0.0", LOCK), ("v8.4.0", None), ("v8.3.0", None),       # v8.x has no bridge at all
    ("v9.0.1", None), ("v9.1.0", None), ("v10.0.0", None), ("dev", None), (None, None)])
def test_the_bridge_lock_reason_names_only_a_v9_without_the_lock(target, reason):
    assert rollback_api.bridge_lock_reason(target) == reason
