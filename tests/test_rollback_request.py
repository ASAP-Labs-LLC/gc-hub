"""Roll back from the browser, the hub's file half (spec D18, plan §9b).

``releases.json`` is what coa-reviewer's updater writes every tick
(``updater.write_releases``); ``rollback-requested`` is claimed by renaming
it to ``rollback-accepted``/``rollback-refused`` (``updater._claim_marker``).
Stdlib only, on temp folders; the watcher's waits go through a fake
``sleep`` that plays the updater.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rollback_request as rr  # noqa: E402

NOW = 1_800_000_000.0


def _releases(data: Path, *, current="v9.0.0", previous="v8.4.0", written_at=NOW, **extra):
    """releases.json exactly as updater.write_releases writes it."""
    data.mkdir(parents=True, exist_ok=True)
    doc = {"current": current, "previous": previous,
           "installed": [current] + ([previous] if previous else []), "held": [],
           "written_at": written_at, "updater": 2, **extra}
    (data / "releases.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return doc


def _claim(data: Path, dest: str, extra: dict) -> None:
    """What updater._claim_marker does: rename, then fill in the outcome,
    which always carries ``refused_at`` or ``accepted_at``."""
    marker = data / "rollback-requested"
    doc = json.loads(marker.read_text(encoding="utf-8"))
    os.replace(marker, data / dest)
    stamp = "refused_at" if dest == "rollback-refused" else "accepted_at"
    (data / dest).write_text(json.dumps({**doc, stamp: time.time(), **extra}), encoding="utf-8")


# ── releases.json ─────────────────────────────────────────────────────────

def test_releases_reads_the_updaters_file_with_its_age(tmp_path):
    doc = _releases(tmp_path)
    got = rr.releases(tmp_path, now=NOW + 30)
    assert got == dict(doc, age_seconds=30.0)


@pytest.mark.parametrize("raw", [
    None,                                                     # absent
    "not json", "[]", json.dumps({"previous": "v8.4.0", "written_at": NOW}),
    json.dumps({"current": "v9.0.0", "previous": "v8.4.0"}),
    json.dumps({"current": "v9.0.0", "previous": "v8.4.0", "written_at": "now"}),
    json.dumps({"current": "v9.0.0", "previous": "../../x", "written_at": NOW}),
    json.dumps({"current": "v9.0.0", "previous": 8, "written_at": NOW}),
    '{"current": "v9.0.0", "previous": null, "written_at": NaN}',
    "x" * (rr.MAX_FILE_BYTES + 1),
])
def test_releases_is_none_for_anything_but_the_updaters_shape(tmp_path, raw):
    if raw is not None:
        (tmp_path / "releases.json").write_text(raw, encoding="utf-8")
    assert rr.releases(tmp_path, now=NOW) is None
    assert rr.releases(None, now=NOW) is None


# ── availability ─────────────────────────────────────────────────────────

def test_available_names_the_target(tmp_path):
    _releases(tmp_path)
    rel = rr.releases(tmp_path, now=NOW + 20)
    assert rr.rollback_available(rel, "v9.0.0", now=NOW + 20) == ("v8.4.0", None)
    assert rr.rollback_available(rel, "V9.0.0 ", now=NOW + 20) == ("v8.4.0", None)


def test_no_file_means_the_updater_cannot_roll_back_yet():
    assert rr.rollback_available(None, "v9.0.0", now=NOW) == (
        None, "The server's updater can't roll back from here yet "
              "(it needs the v9 copy, see DEPLOY.md).")


@pytest.mark.parametrize("age", [rr.RELEASES_MAX_AGE_SECONDS + 1, 3600, -60])
def test_a_stale_file_means_the_updater_is_not_running(tmp_path, age):
    _releases(tmp_path)
    rel = rr.releases(tmp_path, now=NOW + age)
    target, reason = rr.rollback_available(rel, "v9.0.0", now=NOW + age)
    assert target is None and reason == rr.STALE


def test_a_file_from_another_release_is_not_trusted(tmp_path):
    _releases(tmp_path, current="v9.0.1")
    rel = rr.releases(tmp_path, now=NOW)
    target, reason = rr.rollback_available(rel, "v9.0.0", now=NOW)
    assert target is None
    assert reason == ("The server's updater says v9.0.1 is running, but this hub is v9.0.0. "
                      "Wait a minute and reload this page.")


def test_nothing_older_installed(tmp_path):
    _releases(tmp_path, previous=None)
    rel = rr.releases(tmp_path, now=NOW)
    assert rr.rollback_available(rel, "v9.0.0", now=NOW) == (
        None, "No earlier version is installed on the server.")


@pytest.mark.parametrize("previous", ["v9.1.0", "v9.0.1", "v9.0.0", "V9.0.0", "9.0.0"])
def test_a_target_not_older_than_this_hub_is_never_offered(tmp_path, previous):
    """A second guard behind the updater's own rule: Roll back never goes
    forward (or to the version already running)."""
    _releases(tmp_path, previous=previous)
    rel = rr.releases(tmp_path, now=NOW)
    assert rr.rollback_available(rel, "v9.0.0", now=NOW) == (
        None, f"The server's updater would go to {previous}, which is not older than this "
              "hub's v9.0.0, so Roll back is not offered.")


def test_a_checkout_hub_cannot_compare_versions_and_is_not_refused_for_it(tmp_path):
    _releases(tmp_path, current="dev")
    rel = rr.releases(tmp_path, now=NOW)
    assert rr.rollback_available(rel, "dev", now=NOW) == ("v8.4.0", None)


# ── the typed confirmation ───────────────────────────────────────────────

@pytest.mark.parametrize("typed,ok", [
    ("v8.4.0", True), ("8.4.0", True), ("V8.4.0", True), ("  v8.4.0 ", True),
    ("8.4", False), ("v8.4.1", False), ("vv8.4.0", False), ("", False), (None, False),
    (840, False), ("v9.0.0", False),
])
def test_confirm_matches(typed, ok):
    assert rr.confirm_matches(typed, "v8.4.0") is ok


def test_confirm_never_matches_without_a_target():
    assert rr.confirm_matches("", "") is False
    assert rr.confirm_matches("v", "v") is False
    assert rr.confirm_matches("v8.4.0", None) is False


# ── the request file ─────────────────────────────────────────────────────

def test_write_request_shape(tmp_path):
    assert rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0",
                                     by="Ryan C (10.0.0.5)", now=NOW) is True
    doc = json.loads((tmp_path / "rollback-requested").read_text(encoding="utf-8"))
    assert doc == {"from": "v9.0.0", "to": "v8.4.0", "by": "Ryan C (10.0.0.5)", "at": NOW}
    assert rr.rollback_pending(tmp_path)


def test_only_a_regular_file_is_a_waiting_request(tmp_path):
    """Something else at that name (a folder, say) is not a request: never
    "waiting", and it is named so the page can say what is in the way."""
    assert rr.stray_request(tmp_path) is False
    (tmp_path / "rollback-requested").mkdir()
    assert rr.rollback_pending(tmp_path) is False
    assert rr.stray_request(tmp_path) is True
    assert rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a",
                                     now=NOW) is False
    assert rr.STRAY_REQUEST == ("Something named rollback-requested that isn't a request is in "
                                "the data folder; ask whoever looks after the server to remove it.")


def test_a_second_request_is_refused_while_one_waits(tmp_path):
    assert rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a", now=NOW)
    assert rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="b",
                                     now=NOW + 1) is False
    assert json.loads((tmp_path / "rollback-requested").read_text())["by"] == "a"


def test_a_new_request_clears_an_old_outcome(tmp_path):
    (tmp_path / "rollback-refused").write_text(json.dumps({"at": 1.0, "why": "old"}))
    (tmp_path / "rollback-accepted").write_text(json.dumps({"at": 2.0}))
    assert rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a", now=NOW)
    assert not (tmp_path / "rollback-refused").exists()
    assert not (tmp_path / "rollback-accepted").exists()


def test_by_is_bounded(tmp_path):
    rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="x" * 5000, now=NOW)
    assert len(json.loads((tmp_path / "rollback-requested").read_text())["by"]) == rr.MAX_BY


def test_outcomes_are_read_and_matched_to_the_request(tmp_path):
    rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a", now=NOW)
    assert rr.read_rollback_outcome(tmp_path, at=NOW) is None
    _claim(tmp_path, "rollback-refused", {"why": "app is paused", "refused_at": NOW + 3})
    got = rr.read_rollback_outcome(tmp_path, at=NOW)
    assert (got["state"], got["why"], got["to"]) == ("refused", "app is paused", "v8.4.0")
    assert rr.read_rollback_outcome(tmp_path, at=NOW - 100) is None     # another request's


@pytest.mark.parametrize("dest", ["rollback-accepted", "rollback-refused"])
def test_a_half_claimed_outcome_reads_as_not_yet(tmp_path, dest):
    """The updater renames the request first and fills in the outcome after:
    in between, the outcome file holds the request itself, with no
    ``refused_at``/``accepted_at``. That is not an answer yet."""
    rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a", now=NOW)
    os.replace(tmp_path / "rollback-requested", tmp_path / dest)       # renamed, not filled
    assert rr.read_rollback_outcome(tmp_path, at=NOW) is None
    assert rr.read_rollback_outcome(tmp_path) is None
    (tmp_path / dest).write_text("", encoding="utf-8")
    assert rr.read_rollback_outcome(tmp_path) is None
    (tmp_path / dest).write_text('{"from": "v9.0.0", "to"', encoding="utf-8")
    assert rr.read_rollback_outcome(tmp_path) is None
    stamp = "refused_at" if dest == "rollback-refused" else "accepted_at"
    (tmp_path / dest).write_text(json.dumps({"from": "v9.0.0", "to": "v8.4.0", "at": NOW,
                                             stamp: "soon"}), encoding="utf-8")
    assert rr.read_rollback_outcome(tmp_path, at=NOW) is None              # not a time
    (tmp_path / dest).write_text(json.dumps({"from": "v9.0.0", "to": "v8.4.0", "at": NOW,
                                             stamp: NOW + 1}), encoding="utf-8")
    assert rr.read_rollback_outcome(tmp_path, at=NOW)["state"] == dest.split("-")[1]


def test_refused_wins_when_both_exist(tmp_path):
    (tmp_path / "rollback-accepted").write_text(json.dumps({"at": NOW, "accepted_at": NOW + 1}))
    (tmp_path / "rollback-refused").write_text(json.dumps({"at": NOW, "why": "x",
                                                           "refused_at": NOW + 1}))
    assert rr.read_rollback_outcome(tmp_path, at=NOW)["state"] == "refused"


def test_withdraw_and_clear(tmp_path):
    assert rr.withdraw_rollback_request(tmp_path) is False
    rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a", now=NOW)
    assert rr.withdraw_rollback_request(tmp_path) is True
    assert not rr.rollback_pending(tmp_path)
    for name in rr.ROLLBACK_FILES:
        (tmp_path / name).write_text("{}")
    (tmp_path / "switch-requested").write_text("{}")
    assert rr.clear_rollback_files(tmp_path) == 3
    assert [p.name for p in tmp_path.iterdir()] == ["switch-requested"]


# ── the watcher ──────────────────────────────────────────────────────────

class Updater:
    """A fake ``sleep`` that acts as the updater on its ``act_on``-th call."""
    def __init__(self, data, act_on, action):
        self.data, self.act_on, self.action, self.calls = data, act_on, action, 0

    def __call__(self, _seconds):
        self.calls += 1
        if self.calls == self.act_on:
            self.action(self.data)


def _requested(tmp_path):
    rr.write_rollback_request(tmp_path, from_tag="v9.0.0", to_tag="v8.4.0", by="a", now=NOW)


def test_watcher_sees_an_accept(tmp_path):
    _requested(tmp_path)
    sleep = Updater(tmp_path, 3, lambda d: _claim(d, "rollback-accepted", {"accepted_at": NOW + 3}))
    verdict, outcome = rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=sleep)
    assert verdict == "accepted" and outcome["to"] == "v8.4.0"
    assert sleep.calls == 3


def test_watcher_sees_a_refusal(tmp_path):
    _requested(tmp_path)
    sleep = Updater(tmp_path, 2, lambda d: _claim(d, "rollback-refused", {"why": "app is paused"}))
    verdict, outcome = rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=sleep)
    assert (verdict, outcome["why"]) == ("refused", "app is paused")


def test_watcher_withdraws_an_unclaimed_request(tmp_path):
    _requested(tmp_path)
    sleep = Updater(tmp_path, 10 ** 6, lambda d: None)
    assert rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=sleep) == ("unanswered", None)
    assert not rr.rollback_pending(tmp_path)
    assert sleep.calls == 60


def test_a_vanished_marker_without_an_answer_is_not_taken(tmp_path):
    """The marker went and no outcome came (a claim that could not write its
    answer, a file deleted by hand): that is unknown, not "taken". The
    watcher keeps waiting until the pickup deadline and then reports no
    answer; it never acts on a guess (had the updater switched, it would
    have killed this process anyway)."""
    _requested(tmp_path)
    sleep = Updater(tmp_path, 1, lambda d: (d / "rollback-requested").unlink())
    assert rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=sleep) == ("unanswered", None)
    assert sleep.calls >= 60


def test_an_answer_written_after_the_marker_vanished_is_read(tmp_path):
    """The updater's claim fell back to deleting the marker (a sharing
    violation on the rename), then wrote the outcome: still read."""
    _requested(tmp_path)
    doc = json.loads((tmp_path / "rollback-requested").read_text(encoding="utf-8"))

    def updater(seconds, calls=[0]):          # noqa: B006 - a counter for this fake
        calls[0] += 1
        if calls[0] == 1:
            (tmp_path / "rollback-requested").unlink()
        if calls[0] == 10:
            (tmp_path / "rollback-accepted").write_text(
                json.dumps({**doc, "accepted_at": NOW + 10}), encoding="utf-8")
    verdict, outcome = rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=updater)
    assert verdict == "accepted" and outcome["to"] == "v8.4.0"


def test_watcher_gone_just_as_it_withdrew_without_an_answer(tmp_path, monkeypatch):
    _requested(tmp_path)

    def gone_instead(data_dir):            # gone a moment earlier, no outcome written
        (Path(data_dir) / "rollback-requested").unlink()
        return False
    monkeypatch.setattr(rr, "withdraw_rollback_request", gone_instead)
    assert rr.await_rollback(tmp_path, NOW, pickup=3, poll=1,
                             sleep=lambda s: None) == ("unanswered", None)


def test_watcher_ignores_an_outcome_for_another_request(tmp_path):
    _requested(tmp_path)
    (tmp_path / "rollback-refused").write_text(json.dumps({"at": NOW - 500, "why": "old"}))
    sleep = Updater(tmp_path, 2, lambda d: _claim(d, "rollback-accepted", {}))
    verdict, _ = rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=sleep)
    assert verdict == "accepted"


def test_watcher_claimed_just_as_it_withdrew(tmp_path, monkeypatch):
    _requested(tmp_path)

    def claim_instead(data_dir):           # the updater renamed it a moment earlier
        _claim(Path(data_dir), "rollback-refused", {"why": "stale request (age 46s)"})
        return False
    monkeypatch.setattr(rr, "withdraw_rollback_request", claim_instead)
    verdict, outcome = rr.await_rollback(tmp_path, NOW, pickup=3, poll=1, sleep=lambda s: None)
    assert (verdict, outcome["why"]) == ("refused", "stale request (age 46s)")
