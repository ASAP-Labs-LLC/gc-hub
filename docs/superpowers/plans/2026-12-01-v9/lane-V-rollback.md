# Lane V: Version rollback (spec D18) — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §9b contract first. Touches two repos: coa-reviewer (the shared updater) and gc-hub.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Run every pytest with `-p no:cacheprovider` and gate each commit on pytest's own exit status (`set -o pipefail`; never `pytest | tail && git commit`).

**Goal:** Admin · Server gets **Roll back to vX.Y.Z** (admin password, the version typed to confirm), so a bad hub release is undone from the browser. The updater on ASAPSV1 writes `releases.json` every tick and honours a `rollback-requested` file; the hub asks through that file and shows the answer.

**Architecture:** Updater (coa-reviewer `deploy/updater/updater.py`): a pure `rollback_target(installed, current, held)`, `write_releases(app)` and `honour_rollback_request(app)` (the `switch-requested` handshake again: claim by rename, then act), wired into the run loop after `honour_switch_request`. Hub (gc-hub): a stdlib module `rollback_request.py` (the files: read `releases.json`, write/withdraw the request, read the outcome, the watcher's wait), a Blueprint `rollback_api.py` (`GET`/`POST /api/admin/hub/rollback`, hooks into app.py's restart claim), a node-tested `static/js/rollback.js` and its DOM glue `static/js/admin_rollback.js`.

**Tech Stack:** Python 3.12+ stdlib (updater and `rollback_request`), Flask Blueprint, vanilla JS (`node tests/js/run.js`), Selenium smoke.

**How this plan was checked:** every code block below was run in scratch copies of both repos (coa-reviewer `main` at ae66ad9; gc-hub `feat/chemstation-bridge` before lane J merged, then the booted and UI tests again after it). Each task's tests failed as its "Expected: FAIL" says, then passed: coa-reviewer `tests/test_updater.py` went 106 → 159 passed and its whole suite 1,657 passed; in gc-hub the new files pass (44 + 31 + 3 + 1 pytest, the node module, the Selenium smoke in both themes at both sizes) with the whole suite at 3,720 passed, 14 skipped (the one failure, `test_startup.py::...writes_nothing_outside_it`, runs `git status` and fails the same way in an unmodified scratch copy with no `.git`; it passes in a real worktree) and `node tests/js/run.js` all `PASS`. The code here is that code.

## Contract notes

Problems with master §9b against the real code, and what this lane does:

1. **The hub functions are not in `restart_update.py`.** That file must stay byte-identical to coa-reviewer's (CLAUDE.md: "Never edit them here"), and CI compares it with coa-reviewer's **latest release** (`.github/workflows/ci.yml`, `tests/test_restart_update.py::SharedModulesTests`): adding to it would make v9.0.0's CI wait on a COA Reviewer release. §9b's names and signatures live unchanged in a new hub module, **`rollback_request.py`** (`RELEASES_FILE`, `ROLLBACK_FILE`, `ROLLBACK_ACCEPTED_FILE`, `ROLLBACK_REFUSED_FILE`, `RELEASES_MAX_AGE_SECONDS`, `releases`, `rollback_available`, `write_rollback_request`, `read_rollback_outcome`, `withdraw_rollback_request`). "`clear_switch_files()` also clears the three rollback files at start-up" becomes: `app._tidy_switch_files()` (the start-up tidy, after the port guard) also calls `rollback_request.clear_rollback_files`. `restart_update.py` is not touched, so COA Reviewer and its CI are unaffected.
2. **The routes are their own Blueprint, `rollback_api.py`,** because the restart state (`_claim_restart`, `_restart_lock`, `_stop_hub`, `_do_restart`) lives in app.py. app.py hands those in with `rollback_api.configure(...)` (the `hub_control.configure` pattern), so the route tests run on a bare Flask app. The POST uses `ingest_api._admin_body()` (64 KiB, JSON, admin password) and the app's cross-site guard covers it (a POST under `/api/`); the GET is session-only. Both are `session` in the route-fate table (only the tray's exact paths are `local`).
3. **Busy is exactly Restart's rule,** which §9b names but does not spell out: `hub_control.blocking_reasons()` (a purge) is a 409 even with `force`; `hub_control.busy_reasons(export_pass=False)` is a 409 unless `force: true` ("Roll back anyway", as Restart's "Restart anyway"). The GET also returns `blocked` so the page can tell the two apart.
4. **A request holds this process's one restart** (`app._claim_restart()`): a POST while a restart is under way is a 409 (`reason: "restarting"`); while the updater decides, `hub_admin.job_refusal` refuses new admin jobs and the 3 AM restart waits. Refused or unanswered gives the claim back (`app._release_restart`, new). Accepted (or "taken": the marker vanished without an outcome) runs `on_taken=_stop_hub`, as Restart & install does, then waits `ACCEPTED_WAIT_SECONDS` (45 s) to be killed by the updater's switch; still alive, it exits through `_do_restart` and the updater starts it again.
5. **The withdrawal is the watcher's, not the GET's.** §9b says "nothing claimed after `PICKUP_SECONDS` → the hub withdraws the request". A thread started by the POST (`rollback_api.watch` → `rollback_request.await_rollback`, the `restart_policy.await_switch` shape) does it after `PICKUP_SECONDS` = `restart_update.PICKUP_SECONDS` (60 s, above the updater's 45 s freshness), so it happens even with no page open; the GET only reads. Outcome states: `accepted`, `refused` (+ `why`), `unanswered` (withdrawn), `taken` (the marker vanished with no outcome file: the updater's claim fell back to deleting it after a failed rename, so it may be switching; treated like accepted, as `restart_policy` treats "unknown"; the worst case is one needless restart).
6. **Extra fields (additions, nothing removed):** the GET adds `blocked`, `last_rollback` and `pid` (the page's `/healthz` watch compares it, like Restart's); each `sequences` item adds `name` (the display name); `sequences` is `null` when the store can't be read (the page then says it could not check). 409 bodies carry a `reason` code (`not-available`, `pending`, `busy`, `blocked`, `restarting`); a wrong `confirm` is **400** `{error: "Type v8.4.0 to confirm.", reason: "confirm"}` (master §7: "400 for a bad argument").
7. **`releases.json` gains `last_rollback`** (`{from, to, by, at, ok}`, kept in the updater's memory). Without it a rollback whose target failed its health check (the updater switches back by itself) would leave the reloaded page with no word of what happened. The hub shows it for an hour.
8. **`installed` is the updater's folder order** (`release_names_newest_first`, folder mtime, minus `*.unpacking`); `previous` is chosen by version, not by that order. A re-stage touches a folder, so "most recently installed" can be newer than what runs. The CLI `updater.py rollback` keeps its mtime rule (it can roll *forward* after a re-stage): unchanged here because COA Reviewer depends on it, and documented in both repos.
9. **A rollback that reverted lifts the hold on the release still running.** `switch()` holds the target when it won't start; the release we came from was held just before. Left held, it would be skipped as a later rollback target (from v9.0.1 back to v9.0.0, say). `honour_rollback_request` releases it when `current_version()` is still `from` after a switch that failed or raised (an `UpdaterError` from `_stop_app` is caught there, logged and recorded as `ok: false`, instead of escaping to the loop with the running release held).
10. **Active sequences are read straight from schema v5's `sequences` table** (master §2: states `starting`, `running`, `paused`), so lane V depends on no other lane. Before lane S merges the table is missing and the list is `[]`; the tests create the table with `CREATE TABLE IF NOT EXISTS` and insert rows that satisfy lane S's real constraints (one active sequence per instrument), so they pass before and after S.
11. **The "confirm dialog" is inline,** like Restart's (no modal, no `confirm()`): the Server section keeps at most one `btn-primary` (`tests/test_ui_shell_pages.py`), so the Roll back button inside it is `btn btn-danger`. The typed-version rule is in Python (`rollback_request.confirm_matches`) and JS (`GCRollback.confirmMatches`), both tested on the same cases.
12. **The stale reason says why it may be stale.** The updater's loop is blocked while it stages a release (download, venv build, health check: minutes), so `releases.json` goes stale then too: "The server's updater hasn't checked in for over 2 minutes (it may be installing an update, or not running). Try again in a few minutes."
13. **Found, not fixed (for lane R/U):** with a real version in the badge (`v9.0.0`, wider than `dev`), the bottom-right version badge overlaps the Load folder section's "Force backfill (never exported)" checkbox label on `/admin/hub` at 1440×900, scrolled to the top (`tests/test_ui_shell_admin_smoke.py`'s `BADGE_OVERLAP_JS` reports it). The existing smoke tests run as `dev`, so they never see it; this lane's smoke runs as `dev` too.
14. **coa-reviewer gets no new command or flag,** so `tests/test_updater_flags_documented.py` needs no change (it is run). Its docs gain: a `DEPLOY-SETUP.md` section next to the v4.0.0 one (where `switch-requested` is documented), notes under `run` and `rollback` in `docs/UPDATER-FLAGS.md`, a state-file line in `CLAUDE.md`, and a design bullet in the updater's docstring.
15. **Diagnostics:** `releases.json` and `rollback-*` join the bundle's updater files (`diagnostics.UPDATER_FILES` and its `switch-*` glob), read-only and redacted like the rest.
16. **Hub `CLAUDE.md` is lane R's** (master §1). Suggested lines for it are at the end of this plan.

## Files

coa-reviewer (in its own worktree, below):
- Modify: `deploy/updater/updater.py` (docstring; `parse_semver`, `rollback_target` after `releases_to_prune`; a "rollback requested from an app" section after `honour_switch_request`; the run loop)
- Test: `tests/test_updater.py` (appended)
- Modify: `DEPLOY-SETUP.md`, `docs/UPDATER-FLAGS.md`, `CLAUDE.md`
- Run, unchanged: `tests/test_updater_flags_documented.py`, `tests/test_restart_update.py`, `tests/test_restart_switch.py`

gc-hub (in your lane worktree off `feat/chemstation-bridge`):
- Create: `rollback_request.py`, `rollback_api.py`, `static/js/rollback.js`, `static/js/admin_rollback.js`
- Modify: `app.py` (one import, one Blueprint, `_tidy_switch_files`, `_release_restart` + `rollback_api.configure`), `templates/hub_admin.html` (Server section, two scripts, `admin.css?v=3`), `static/css/admin.css` (one rule), `diagnostics.py`, `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md` (one row), `tests/js/run.js` (one entry), `DEPLOY.md`, `RELEASING.md`
- Test: `tests/test_rollback_request.py`, `tests/test_rollback_api.py`, `tests/test_rollback_boot.py`, `tests/js/rollback.test.js`, `tests/test_ui_rollback_smoke.py`, `tests/test_diagnostics.py` (one test appended)

Order: V1 → V5 (coa-reviewer), then V6 → V12 (gc-hub). Lanes H and U also edit `app.py` and the route-fate table: keep each lane V edit on its own lines (the row goes right after `/api/restart`, not at the table's end) so merges stay trivial. The gc-hub tasks need nothing from coa-reviewer to pass (the tests write the updater's files themselves), so a second builder may start V6 at once; DEPLOY.md (V12) needs V5 merged only for its wording to be true.

## Before you start

- **coa-reviewer: never work in `~/Projects/coa-reviewer`** (it has uncommitted changelog edits from another workflow). Make your own worktree off coa-reviewer's `main` as on GitHub (the local `main` there lags):

  ```bash
  git -C ~/Projects/coa-reviewer fetch origin
  git -C ~/Projects/coa-reviewer worktree add ~/Projects/coa-reviewer-rollback -b updater/rollback-request origin/main
  cd ~/Projects/coa-reviewer-rollback
  ```

  Its tests run with the main checkout's virtualenv (read-only use; `pytest.ini` adds `-q`): `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`. The baseline is `106 passed`.
- **gc-hub:** your own worktree off `feat/chemstation-bridge` (master §0), e.g. `git -C ~/Projects/gc-hub worktree add ~/Projects/gc-hub/.claude/worktrees/v9-lane-v -b v9/lane-v feat/chemstation-bridge`, then `source ~/Projects/gc-hub/.venv/bin/activate` (Python 3.12 with pytest, Flask, netCDF4, Selenium; the system `python3` has none of them).
- Never `import app` in a test; boot it (`tests/bootapp.py`) or mount the Blueprint on a bare Flask app.

---

### Task V1: `rollback_target` (coa-reviewer)

**Files:**
- Modify: `deploy/updater/updater.py` (after `releases_to_prune`)
- Test: `tests/test_updater.py` (append)

- [ ] **Step 1: Write the failing tests.** Append to the end of `tests/test_updater.py`:

```python
# ── rollback requested from an app (gc-hub v9, spec D18) ────────────────────
# rollback_target: semver-older only, never held, never newer; the folder age
# order release_names_newest_first gives is deliberately ignored.

@pytest.mark.parametrize("tag,want", [
    ("v8.4.0", (8, 4, 0)), ("8.4.0", (8, 4, 0)), ("V10.0.12", (10, 0, 12)),
    (" v1.2.3 ", (1, 2, 3)), ("v9.0.0-rc.1", None), ("v9.0.0.unpacking", None),
    ("dev", None), ("v9.0", None), ("", None), (None, None), (9, None),
])
def test_parse_semver(tag, want):
    assert updater.parse_semver(tag) == want


def test_rollback_target_is_the_newest_older_release():
    installed = ["v8.3.0", "v9.0.0", "v8.4.0", "v8.10.0", "v7.9.9"]
    assert updater.rollback_target(installed, "v9.0.0", []) == "v8.10.0"


def test_rollback_target_ignores_folder_age_and_never_rolls_forward():
    # v9.0.1 was re-staged most recently (newest folder): still not a target
    assert updater.rollback_target(["v9.0.1", "v9.0.0", "v8.4.0"], "v9.0.0", []) == "v8.4.0"


def test_rollback_target_skips_held_tags_case_insensitively():
    installed = ["v9.0.0", "v8.4.0", "v8.3.0"]
    assert updater.rollback_target(installed, "v9.0.0", ["V8.4.0"]) == "v8.3.0"
    assert updater.rollback_target(installed, "v9.0.0", ["v8.4.0", "v8.3.0"]) is None


def test_rollback_target_skips_prereleases_and_junk_folders():
    installed = ["v9.0.0", "v8.5.0-rc.1", "v8.4.0.unpacking", "notes", "v8.4.0"]
    assert updater.rollback_target(installed, "v9.0.0", []) == "v8.4.0"


def test_rollback_target_none_without_an_older_release():
    assert updater.rollback_target(["v9.0.0"], "v9.0.0", []) is None
    assert updater.rollback_target(["v9.0.1", "v9.0.0"], "v9.0.0", []) is None
    assert updater.rollback_target([], "v9.0.0", []) is None


@pytest.mark.parametrize("current", ["dev", "", None, "v9.0.0-rc.1"])
def test_rollback_target_none_when_current_is_not_a_plain_version(current):
    assert updater.rollback_target(["v9.0.0", "v8.4.0"], current, []) is None
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`
Expected: FAIL, `20 failed, 106 passed`: `AttributeError: module 'updater' has no attribute 'parse_semver'` (11) and `... 'rollback_target'` (9).

- [ ] **Step 3: Implement.** In `deploy/updater/updater.py`, insert after the last line of `releases_to_prune` (`    return doomed`) and before the `# ── staged.json ──` banner (two blank lines on each side):

```python
_SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$", re.IGNORECASE)


def parse_semver(tag: Optional[str]) -> Optional[Tuple[int, int, int]]:
    """``(major, minor, patch)`` from a plain ``vX.Y.Z`` (or ``X.Y.Z``) tag,
    else ``None`` — a prerelease (``v9.0.0-rc.1``), ``"dev"``, a half-unpacked
    ``v9.0.0.unpacking`` folder. Same rule as the apps' restart_update."""
    if not isinstance(tag, str):
        return None
    m = _SEMVER.match(tag.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def rollback_target(installed: Iterable[str], current: Optional[str],
                    held: Iterable[str]) -> Optional[str]:
    """Where a rollback requested from an app goes: of the ``installed``
    release folders, the highest plain ``vX.Y.Z`` that is strictly **older**
    than ``current`` and not ``held``. ``None`` when ``current`` is not a
    plain version or nothing qualifies.

    Ordering by version, never by folder age, on purpose: re-staging a newer
    release touches its folder, so "most recently installed" can be newer
    than what is running, and a rollback that rolls forward is not one. A
    held tag (one already rolled back from, or one that failed after a
    switch) is never a target, so a replayed request cannot walk back into
    it."""
    cur = parse_semver(current)
    if cur is None:
        return None
    guard = {t.strip().casefold() for t in held if isinstance(t, str)}
    best: Optional[str] = None
    best_v: Optional[Tuple[int, int, int]] = None
    for name in installed:
        v = parse_semver(name)
        if v is None or v >= cur or name.strip().casefold() in guard:
            continue
        if best_v is None or v > best_v:
            best, best_v = name, v
    return best
```

- [ ] **Step 4: Run them and watch them pass.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`
Expected: PASS, `126 passed`.

- [ ] **Step 5: Commit.**

```bash
git add deploy/updater/updater.py tests/test_updater.py
git commit -m "updater: rollback_target picks the newest older release that is not held" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V2: `write_releases` (coa-reviewer)

**Files:**
- Modify: `deploy/updater/updater.py` (a new section after `honour_switch_request`)
- Test: `tests/test_updater.py` (append)

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_updater.py` (the fixture gives every test empty process-lifetime dicts; `raising=False` lets it run before they exist):

```python
@pytest.fixture(autouse=True)
def _fresh_rollback_state(monkeypatch):
    """_LAST_ROLLBACK and _RELEASES_WRITE_FAILING live as long as the updater
    process does; every test gets empty ones."""
    monkeypatch.setattr(updater, "_LAST_ROLLBACK", {}, raising=False)
    monkeypatch.setattr(updater, "_RELEASES_WRITE_FAILING", {}, raising=False)


def _installed(app, *names):
    """Release folders in app.releases_dir, created oldest first (so the
    folder-age order is the reverse of ``names``)."""
    for n in names:
        (app.releases_dir / n).mkdir(parents=True, exist_ok=True)


def test_write_releases_reports_current_previous_installed_and_held(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _installed(app, "v8.3.0", "v8.4.0", "v9.0.0")
    monkeypatch.setattr(app, "current_version", lambda: "v9.0.0")
    monkeypatch.setattr(app, "release_names_newest_first",
                        lambda: ["v9.0.0", "v8.4.0", "v8.3.0", "v9.0.1.unpacking"])
    updater.hold_tag(app.data_dir, "v8.4.0")
    assert updater.write_releases(app, now=1700000000.5) is True
    doc = json.loads((app.data_dir / "releases.json").read_text(encoding="utf-8"))
    assert doc == {"current": "v9.0.0", "previous": "v8.3.0",
                   "installed": ["v9.0.0", "v8.4.0", "v8.3.0"], "held": ["v8.4.0"],
                   "written_at": 1700000000.5, "updater": 2}
    assert not (app.data_dir / "releases.json.tmp").exists()


def test_write_releases_previous_is_null_without_an_older_release(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _installed(app, "v9.0.0")
    monkeypatch.setattr(app, "current_version", lambda: "v9.0.0")
    assert updater.write_releases(app) is True
    doc = json.loads((app.data_dir / "releases.json").read_text(encoding="utf-8"))
    assert doc["previous"] is None and doc["installed"] == ["v9.0.0"]
    assert abs(doc["written_at"] - time.time()) < 5


def test_write_releases_carries_the_last_rollback(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    monkeypatch.setattr(app, "current_version", lambda: "v9.0.0")
    updater._LAST_ROLLBACK[app.name] = {"from": "v9.0.0", "to": "v8.4.0", "by": "R (10.0.0.5)",
                                        "at": 1.0, "ok": False}
    updater.write_releases(app, now=2.0)
    doc = json.loads((app.data_dir / "releases.json").read_text(encoding="utf-8"))
    assert doc["last_rollback"] == {"from": "v9.0.0", "to": "v8.4.0", "by": "R (10.0.0.5)",
                                    "at": 1.0, "ok": False}


def test_write_releases_replaces_atomically_and_never_raises(tmp_path, monkeypatch, caplog):
    caplog.set_level("INFO", logger="updater")
    app = _coa_app(tmp_path)
    monkeypatch.setattr(app, "current_version", lambda: "v9.0.0")
    updater.write_releases(app, now=1.0)
    real_replace = updater.os.replace

    def fail_replace(*a, **k):
        raise OSError("sharing violation")
    monkeypatch.setattr(updater.os, "replace", fail_replace)
    assert updater.write_releases(app, now=2.0) is False
    assert updater.write_releases(app, now=3.0) is False
    # the old file is still whole, and the failure was logged once, not per tick
    assert json.loads((app.data_dir / "releases.json").read_text())["written_at"] == 1.0
    assert caplog.text.count("could not write releases.json") == 1
    monkeypatch.setattr(updater.os, "replace", real_replace)
    assert updater.write_releases(app, now=4.0) is True
    assert "is being written again" in caplog.text
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`
Expected: FAIL, `4 failed, 126 passed`, each `AttributeError: module 'updater' has no attribute 'write_releases'`.

- [ ] **Step 3: Implement.** In `deploy/updater/updater.py`, after the last line of `honour_switch_request` (`    return switch(app, canonical_tag)`) and before the `# ── GitHub ──` banner, insert (two blank lines on each side):

```python
# ── rollback requested from an app (gc-hub v9, spec D18) ────────────────────
#
# The GC hub's Admin · Server > Roll back asks for the previous release from
# the browser, so nobody needs remote desktop for it. Every supervision tick
# the updater tells the app what a rollback would do (releases.json), and it
# honours a rollback-requested marker exactly like switch-requested: claimed
# by renaming it to rollback-accepted or rollback-refused (with why), never
# just deleted. COA Reviewer never writes the marker; releases.json is one
# more small file in its data dir.

RELEASES_FILE = "releases.json"                # gc-hub rollback_request.RELEASES_FILE
ROLLBACK_REQUEST_FILE = "rollback-requested"   # rollback_request.ROLLBACK_FILE
ROLLBACK_ACCEPTED_FILE = "rollback-accepted"   # rollback_request.ROLLBACK_ACCEPTED_FILE
ROLLBACK_REFUSED_FILE = "rollback-refused"     # rollback_request.ROLLBACK_REFUSED_FILE
RELEASES_FORMAT = 2   # releases.json's "updater" field: the rollback-aware updater

# app name -> the last rollback this process carried out for it
# ({"from", "to", "by", "at", "ok"}), reported in releases.json so the app
# can say what happened after it was restarted. Process-lifetime only.
_LAST_ROLLBACK: dict = {}
# app name -> True while releases.json cannot be written (logged once).
_RELEASES_WRITE_FAILING: dict = {}


def releases_doc(app: "App", *, now: float) -> dict:
    """What ``releases.json`` says: the running release, where a rollback
    would go (``previous``, see :func:`rollback_target`), the installed and
    held tags, when this was written, and the last rollback, if any."""
    current = app.current_version()
    installed = [n for n in app.release_names_newest_first()
                 if not n.endswith(".unpacking")]
    held = _read_held_tags(app.data_dir)
    doc = {
        "current": current,
        "previous": rollback_target(installed, current, held),
        "installed": installed,
        "held": held,
        "written_at": now,
        "updater": RELEASES_FORMAT,
    }
    last = _LAST_ROLLBACK.get(app.name)
    if last:
        doc["last_rollback"] = dict(last)
    return doc


def write_releases(app: "App", *, now: Optional[float] = None) -> bool:
    """Write ``<data>\\releases.json`` atomically (temp file + ``os.replace``,
    like ``staged.json``). The app reads ``written_at`` to tell a live updater
    from an absent or old one. Never raises; a failure is logged once, not
    every tick."""
    data_dir = Path(app.data_dir)
    doc = releases_doc(app, now=time.time() if now is None else now)
    tmp = data_dir / f"{RELEASES_FILE}.tmp"
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        os.replace(tmp, data_dir / RELEASES_FILE)
    except OSError as exc:
        if not _RELEASES_WRITE_FAILING.get(app.name):
            log.warning("[%s] could not write %s: %s", app.name, RELEASES_FILE, exc)
        _RELEASES_WRITE_FAILING[app.name] = True
        return False
    if _RELEASES_WRITE_FAILING.pop(app.name, False):
        log.info("[%s] %s is being written again", app.name, RELEASES_FILE)
    return True
```

- [ ] **Step 4: Run them and watch them pass.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`
Expected: PASS, `130 passed`.

- [ ] **Step 5: Commit.**

```bash
git add deploy/updater/updater.py tests/test_updater.py
git commit -m "updater: write releases.json (current, previous, installed, held) for the apps" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V3: `honour_rollback_request` (coa-reviewer)

**Files:**
- Modify: `deploy/updater/updater.py` (after `write_releases`)
- Test: `tests/test_updater.py` (append)

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_updater.py`. `switch` is always patched: the accept path checks the order (accepted file and hold *before* `switch(force=True)`), a switch that fails or raises lifts the hold on the release still running, every refusal checks `switch` is never called and nothing is held.

```python
def _rollback_marker(app, *, frm="v9.0.0", to="v8.4.0", by="Ryan C (10.0.0.5)", at=None):
    at = time.time() if at is None else at
    (app.data_dir / "rollback-requested").write_text(
        json.dumps({"from": frm, "to": to, "by": by, "at": at}), encoding="utf-8")


def _rollback_ready(app, monkeypatch, *, current="v9.0.0", installed=("v8.3.0", "v8.4.0", "v9.0.0")):
    _installed(app, *installed)
    monkeypatch.setattr(app, "current_version", lambda: current)


def _refused_why(app):
    assert not (app.data_dir / "rollback-requested").exists()
    return json.loads((app.data_dir / "rollback-refused").read_text(encoding="utf-8"))["why"]


def test_honour_rollback_request_noop_without_marker(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert list(app.data_dir.iterdir()) == []


def test_honour_rollback_request_accepts_holds_current_then_forces_the_switch(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    _rollback_marker(app)
    seen = {}

    def fake_switch(a, tag, **kw):
        seen.update(tag=tag, kw=kw, held=updater._is_held(app.data_dir, "v9.0.0"),
                    accepted=(app.data_dir / "rollback-accepted").exists())
        return True
    monkeypatch.setattr(updater, "switch", fake_switch)
    assert updater.honour_rollback_request(app) is True
    assert seen == {"tag": "v8.4.0", "kw": {"force": True}, "held": True, "accepted": True}
    assert not (app.data_dir / "rollback-requested").exists()
    doc = json.loads((app.data_dir / "rollback-accepted").read_text(encoding="utf-8"))
    assert (doc["from"], doc["to"], doc["by"]) == ("v9.0.0", "v8.4.0", "Ryan C (10.0.0.5)")
    assert "accepted_at" in doc and isinstance(doc["at"], float)
    assert updater._is_held(app.data_dir, "v9.0.0")          # never reinstalls itself
    last = updater._LAST_ROLLBACK[app.name]
    assert (last["from"], last["to"], last["ok"]) == ("v9.0.0", "v8.4.0", True)


def test_a_rollback_that_reverted_lifts_the_hold_on_the_release_still_running(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    _rollback_marker(app)

    def failed_switch(a, tag, **kw):      # what switch() does when the target won't start
        updater.hold_tag(app.data_dir, tag)
        return False
    monkeypatch.setattr(updater, "switch", failed_switch)
    assert updater.honour_rollback_request(app) is False
    assert not updater._is_held(app.data_dir, "v9.0.0")       # still running: not abandoned
    assert updater._is_held(app.data_dir, "v8.4.0")           # proven unhealthy
    assert updater._LAST_ROLLBACK[app.name]["ok"] is False
    assert (app.data_dir / "rollback-accepted").exists()


def test_a_rollback_that_raised_is_recorded_and_lifts_the_hold(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    _rollback_marker(app)

    def stuck(a, tag, **kw):
        raise updater.UpdaterError("port 5560 still has a listener")
    monkeypatch.setattr(updater, "switch", stuck)
    assert updater.honour_rollback_request(app) is False
    assert not updater._is_held(app.data_dir, "v9.0.0")
    assert updater._LAST_ROLLBACK[app.name]["ok"] is False


@pytest.mark.parametrize("marker,setup,why", [
    ({"at": -60.0}, None, "stale request"),
    ({"at": +60.0}, None, "stale request"),
    ({}, "paused", "app is paused"),
    ({}, "switching", "a switch is already in progress"),
    ({"frm": "v9.0.1"}, None, "the request was made on v9.0.1, but v9.0.0 is running now"),
    ({"to": "v8.3.0"}, None, "the request asks for v8.3.0, but the release to roll back to is v8.4.0"),
    ({"to": "v9.0.1"}, None, "the request asks for v9.0.1, but the release to roll back to is v8.4.0"),
])
def test_rollback_request_refusals(tmp_path, monkeypatch, marker, setup, why):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch, installed=("v8.3.0", "v8.4.0", "v9.0.0", "v9.0.1"))
    kw = dict(marker)
    if "at" in kw:
        kw["at"] = time.time() + kw["at"]
    _rollback_marker(app, **kw)
    if setup:
        (app.data_dir / setup).write_text("x", encoding="utf-8")
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert _refused_why(app).startswith(why)
    assert not (app.data_dir / "rollback-accepted").exists()
    assert not updater._is_held(app.data_dir, "v9.0.0")
    assert app.name not in updater._LAST_ROLLBACK


def test_rollback_request_to_a_held_release_is_refused(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    updater.hold_tag(app.data_dir, "v8.4.0")
    _rollback_marker(app, to="v8.4.0")
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert _refused_why(app) == ("the request asks for v8.4.0, but the release to roll back "
                                 "to is v8.3.0")


def test_rollback_request_without_an_older_release_is_refused(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch, installed=("v9.0.0",))
    _rollback_marker(app)
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert _refused_why(app) == "no older release is installed to roll back to from v9.0.0"


def test_rollback_request_refused_when_the_release_folder_is_missing(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch, installed=("v9.0.0",))
    monkeypatch.setattr(app, "release_names_newest_first", lambda: ["v9.0.0", "v8.4.0"])
    _rollback_marker(app)            # v8.4.0 is listed but its folder is gone
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert _refused_why(app) == "release folder v8.4.0 is missing"


def test_a_replayed_request_never_rolls_back_twice(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    running = {"v": "v9.0.0"}
    monkeypatch.setattr(app, "current_version", lambda: running["v"])

    def fake_switch(a, tag, **kw):
        running["v"] = tag
        return True
    monkeypatch.setattr(updater, "switch", fake_switch)
    at = time.time()
    _rollback_marker(app, at=at)
    assert updater.honour_rollback_request(app) is True
    assert running["v"] == "v8.4.0"
    _rollback_marker(app, at=at)                   # the very same request again
    assert updater.honour_rollback_request(app) is False
    assert running["v"] == "v8.4.0"
    assert _refused_why(app) == "the request was made on v9.0.0, but v8.4.0 is running now"


@pytest.mark.parametrize("bad_marker", [
    "garbage", "[]",
    json.dumps({"to": "v8.4.0", "at": 1.0}),                       # no from
    json.dumps({"from": "v9.0.0", "at": 1.0}),                     # no to
    json.dumps({"from": "", "to": "v8.4.0", "at": 1.0}),
    json.dumps({"from": "v9.0.0", "to": "x" * 65, "at": 1.0}),
    json.dumps({"from": "v9.0.0", "to": "v8.4.0"}),                # no at
    json.dumps({"from": "v9.0.0", "to": "v8.4.0", "at": "now"}),
    json.dumps({"from": "v9.0.0", "to": "v8.4.0", "at": True}),
    '{"from": "v9.0.0", "to": "v8.4.0", "at": NaN}',
    '{"from": "v9.0.0", "to": "v8.4.0", "at": Infinity}',
])
def test_unreadable_rollback_request_is_refused(tmp_path, monkeypatch, bad_marker):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    (app.data_dir / "rollback-requested").write_text(bad_marker, encoding="utf-8")
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert _refused_why(app) == "malformed rollback request"


def test_a_withdrawn_request_is_never_acted_on(tmp_path, monkeypatch):
    """The app withdraws (deletes) an unclaimed request after a minute. If
    that lands between the updater's read and its claim, the claim fails and
    nothing moves: claiming comes before switching."""
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    _rollback_marker(app)
    real_claim = updater._claim_marker

    def withdrawn_first(path, dest, payload):
        path.unlink()                 # the app withdrew it just now
        return real_claim(path, dest, payload)
    monkeypatch.setattr(updater, "_claim_marker", withdrawn_first)
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    assert not updater._is_held(app.data_dir, "v9.0.0")
    assert not (app.data_dir / "rollback-accepted").exists()


def test_rollback_claim_failure_is_not_retried_on_the_next_tick(tmp_path, monkeypatch):
    app = _coa_app(tmp_path)
    _rollback_ready(app, monkeypatch)
    _rollback_marker(app)
    attempts = []

    def fail_replace(*a, **k):
        attempts.append("replace")
        raise OSError("sharing violation")

    def fail_unlink(self, *a, **k):
        attempts.append("unlink")
        raise OSError("sharing violation")
    monkeypatch.setattr(updater.os, "replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", fail_unlink)
    monkeypatch.setattr(updater, "switch", lambda *a, **k: pytest.fail("must not switch"))
    assert updater.honour_rollback_request(app) is False
    first = len(attempts)
    assert first > 0
    assert updater.honour_rollback_request(app) is False
    assert len(attempts) == first
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`
Expected: FAIL, `28 failed, 130 passed`, each `AttributeError: module 'updater' has no attribute 'honour_rollback_request'. Did you mean: 'honour_switch_request'?`

- [ ] **Step 3: Implement.** In `deploy/updater/updater.py`, right after `write_releases` (its last line is `    return True`), insert (two blank lines before; the `# ── GitHub ──` banner stays two blank lines after):

```python
def _read_rollback_marker(path: Path) -> Tuple[Optional[dict], str]:
    """``(doc, "")`` if the rollback marker is usable, else ``(partial or
    None, why)``. Bounded to MAX_MARKER_BYTES; ``from``/``to`` must be short
    non-empty strings and ``at`` a finite number (see _read_switch_marker for
    why NaN/Infinity are refused)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_MARKER_BYTES)
    except OSError as exc:
        return None, f"could not read rollback request: {exc}"
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "malformed rollback request"
    if not isinstance(doc, dict):
        return None, "malformed rollback request"
    frm, to, at = doc.get("from"), doc.get("to"), doc.get("at")
    tags_ok = all(isinstance(t, str) and 0 < len(t.strip()) <= MAX_TAG_LEN for t in (frm, to))
    at_ok = (isinstance(at, (int, float)) and not isinstance(at, bool)
             and math.isfinite(at))
    if not tags_ok or not at_ok:
        return doc, "malformed rollback request"
    return doc, ""


def _refuse_rollback_request(app: "App", *, frm: str, to: str, at: float,
                             current: str, target: Optional[str]) -> str:
    """Why a rollback request must be refused, or ``""``. ``from`` must be
    the running release and ``to`` the one :func:`rollback_target` picks now,
    so a stale or replayed request can never roll back twice, roll forward,
    or land on a held release."""
    reason = _pause_reason(app.data_dir)
    if reason:
        return reason
    age = time.time() - float(at)
    if not (-5.0 <= age <= MAX_REQUEST_AGE_SECONDS):
        return f"stale request (age {age:.0f}s)"
    if differs_from(frm, current):
        return f"the request was made on {frm}, but {current} is running now"
    if not target:
        return f"no older release is installed to roll back to from {current}"
    if differs_from(to, target):
        return f"the request asks for {to}, but the release to roll back to is {target}"
    if not (app.releases_dir / target).is_dir():
        return f"release folder {target} is missing"
    return ""


def honour_rollback_request(app: "App") -> bool:
    """The app asked to go back to the previous release: do it now.

    Refused (claimed as ``rollback-refused`` with ``why``) unless the request
    is well-formed and fresh, the app is not paused or mid-switch, ``from``
    is the running release and ``to`` is :func:`rollback_target`. Accepted
    (claimed as ``rollback-accepted`` *before* anything moves): the running
    release is held, so nothing walks back into it by itself, then
    ``switch(force=True)``, which health-checks the target and reverts by
    itself if it will not start. If it reverted, the hold on the release we
    are still running is lifted again: it was not abandoned after all.
    Returns True only when the rollback happened."""
    path = Path(app.data_dir) / ROLLBACK_REQUEST_FILE
    try:
        st = path.stat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("[%s] could not stat rollback request: %s", app.name, exc)
        return False

    key = str(path)
    if _CLAIM_FAILURES.get(key) == st.st_mtime:
        return False  # already failed to claim this exact file; do not loop on it

    doc, why = _read_rollback_marker(path)
    doc = doc if isinstance(doc, dict) else {}
    frm, to, at = doc.get("from"), doc.get("to"), doc.get("at")
    by = doc.get("by") if isinstance(doc.get("by"), str) else "someone"
    current = app.current_version()
    target: Optional[str] = None
    if not why:
        target = rollback_target(app.release_names_newest_first(), current,
                                 _read_held_tags(app.data_dir))
        why = _refuse_rollback_request(app, frm=frm, to=to, at=at,
                                       current=current, target=target)

    now = time.time()
    if why:
        log.warning("[%s] rollback requested by %r refused: %s", app.name, by, why)
        ok = _claim_marker(path, Path(app.data_dir) / ROLLBACK_REFUSED_FILE,
                           {"from": frm, "to": to, "by": by, "at": at, "why": why,
                            "refused_at": now})
        if not ok:
            _CLAIM_FAILURES[key] = st.st_mtime
        return False

    log.warning("[%s] %r asked to roll back from %s to %s — rolling back now",
                app.name, by, current, target)
    ok = _claim_marker(path, Path(app.data_dir) / ROLLBACK_ACCEPTED_FILE,
                       {"from": frm, "to": to, "by": by, "at": at, "accepted_at": now})
    if not ok:
        _CLAIM_FAILURES[key] = st.st_mtime
        return False
    hold_tag(app.data_dir, current)
    try:
        switched = switch(app, target, force=True)
    except Exception:   # e.g. UpdaterError: the old release would not stop
        log.exception("[%s] rollback to %s failed", app.name, target)
        switched = False
    if not switched and not differs_from(app.current_version(), current):
        release_tag(app.data_dir, current)
        log.error("[%s] rollback to %s did not take; still on %s", app.name, target, current)
    _LAST_ROLLBACK[app.name] = {"from": current, "to": target, "by": by,
                                "at": time.time(), "ok": bool(switched)}
    return switched
```

- [ ] **Step 4: Run them and watch them pass.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py`
Expected: PASS, `158 passed`.

- [ ] **Step 5: Commit.**

```bash
git add deploy/updater/updater.py tests/test_updater.py
git commit -m "updater: honour rollback-requested (claim by rename, hold, switch force)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V4: Wire both into the run loop (coa-reviewer)

**Files:**
- Modify: `deploy/updater/updater.py` (`main`'s `while True:` loop; the module docstring)
- Test: `tests/test_updater.py` (append)

- [ ] **Step 1: Write the failing test.** Append to `tests/test_updater.py`:

```python
def test_loop_wiring_honours_rollback_then_writes_releases(tmp_path):
    """Source-level guard, like the one above: each tick, after the switch
    request, the rollback request is honoured and then releases.json is
    written (so it already shows a rollback that just happened), each in its
    own try."""
    src = (Path(__file__).resolve().parent.parent / "deploy" / "updater"
           / "updater.py").read_text(encoding="utf-8")
    loop = src[src.index("while True:"):]
    i_switch = loop.index("honour_switch_request(a")
    i_rollback = loop.index("honour_rollback_request(a)")
    i_releases = loop.index("write_releases(a)")
    i_poll = loop.index("poll_once(a, token)")
    assert i_switch < i_rollback < i_releases < i_poll
    assert loop[i_switch:i_rollback].count("except Exception:") >= 1
    assert loop[i_rollback:i_releases].count("except Exception:") >= 1
    assert loop[i_releases:i_poll].count("except Exception:") >= 1
```

- [ ] **Step 2: Run it and watch it fail.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py -k loop_wiring_honours_rollback`
Expected: FAIL, `1 failed, 158 deselected`: `ValueError: substring not found`.

- [ ] **Step 3: Implement.** In `main`, inside `for a in chosen:` of the `while True:` loop, the block after supervision is:

```python
            try:
                honour_switch_request(a, poll_interval=interval)
            except Exception:
                log.exception("[%s] unhandled error honouring a switch request", a.name)
```

Add right after it (same indentation, a blank line between):

```python

            try:
                honour_rollback_request(a)
            except Exception:
                log.exception("[%s] unhandled error honouring a rollback request", a.name)

            try:
                write_releases(a)
            except Exception:
                log.exception("[%s] unhandled error writing %s", a.name, RELEASES_FILE)
```

Then the module docstring: replace

```
  restart instead, never a switch nobody asked for. This is the *only* way a
  switch happens without a person typing the ``switch`` command: it is not
  wired to the app's 3 AM self-restart, which stays a same-version respawn.
```

with

```
  restart instead, never a switch nobody asked for. Apart from a rollback
  asked for the same way (below), this is the *only* way a switch happens
  without a person typing the ``switch`` command: it is not wired to the
  app's 3 AM self-restart, which stays a same-version respawn.
* **An app may ask for a rollback.** ``rollback-requested`` is the GC hub's
  Roll back button. It goes only to ``rollback_target`` (the newest installed
  release older than the running one that is not held), only if the request
  is fresh and names exactly that move, and the release left is held.
  ``releases.json``, rewritten every supervision tick, tells the app what
  that move would be.
```

- [ ] **Step 4: Run the updater's tests and watch them pass.**

Run: `~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py tests/test_updater_flags_documented.py tests/test_restart_update.py tests/test_restart_switch.py`
Expected: PASS (`237 passed` on ae66ad9's tree, `test_updater.py` alone 159; the count moves with `main`, failures must be 0).

- [ ] **Step 5: Commit.**

```bash
git add deploy/updater/updater.py tests/test_updater.py
git commit -m "updater: each tick honours a rollback request, then writes releases.json" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V5: coa-reviewer docs, full suite, merge (coa-reviewer)

**Files:**
- Modify: `DEPLOY-SETUP.md`, `docs/UPDATER-FLAGS.md`, `CLAUDE.md`

- [ ] **Step 1: `DEPLOY-SETUP.md`.** After the "v4.0.0 one-time step" section (it ends with "consistent snapshot) in any backup of `C:\ASAPApps\coa\data`." and a `---` line), insert this section before `## 1. What exists today`, followed by its own `---` line:

```markdown
## GC hub v9.0.0 one-time step (Roll back from the browser)

GC hub v9.0.0 adds **Roll back** to its Admin · Server page, so a bad GC hub
release can be undone without remote desktop. The updater's half is in
`deploy/updater/updater.py`:

- Every supervision tick (~20 s) it writes `<data>\releases.json` for each
  app: `current` (the running release), `previous` (`rollback_target`: the
  newest installed release older than `current` that is not in
  `held-tags.json`, or `null`), `installed`, `held`, `written_at` and
  `"updater": 2`, plus `last_rollback` after one. The hub greys the button
  out when the file is missing or more than 2 minutes old.
- Right after `switch-requested` it honours `<data>\rollback-requested`
  (`{"from", "to", "by", "at"}`), claimed by renaming it to
  `rollback-accepted` or `rollback-refused` (with `why`), exactly like the
  switch handshake. Refused unless fresh (`MAX_REQUEST_AGE_SECONDS`, 45 s),
  not paused, no switch under way, `from` is the running release and `to` is
  exactly `rollback_target(...)` now (so a stale or replayed request never
  rolls back twice, rolls forward, or lands on a held release). Accepted: the
  running release is held, then `switch(app, to, force=True)`, which
  health-checks `to` and switches back by itself if it will not start (the
  hold on the release still running is then lifted).

**Do once, on ASAPSV1, before GC hub v9.0.0 is installed:** copy this repo's
`deploy/updater/updater.py` to `C:\ASAPApps\updater\updater.py` (keep the
old one as `updater.py.bak`) and restart the updater's scheduled task. Check:
within a minute `C:\ASAPApps\gc\data\releases.json` (and
`C:\ASAPApps\coa\data\releases.json`) appears, and its `written_at` moves
every ~20 s.

**COA Reviewer is unaffected.** It never writes `rollback-requested`, and
`releases.json` is one more small file in its data folder. Its Restart (the
switch handshake), auto-switch and the CLI `rollback` work exactly as before.

**Until the copy is done**, the hub's button stays greyed out ("needs the v9
copy"). An old updater neither writes `releases.json` nor reads
`rollback-requested`; the hub does not send a request without a fresh
`releases.json`, and withdraws any request nobody claims within a minute.
```

- [ ] **Step 2: `docs/UPDATER-FLAGS.md`.** Under `### run`, after the paragraph ending "keeping the lab's apps up outranks checking for releases.", add:

```markdown
After supervising, each pass answers what the apps asked for, in this order: a
restart-time `switch-requested` (Restart & install), then a `rollback-requested`
(the GC hub's Roll back button), then it rewrites `releases.json` in the app's
data dir (the running release, where a rollback would go, `written_at`). See
`DEPLOY-SETUP.md`, "GC hub v9.0.0 one-time step". These are files, not
commands or flags.
```

Under `### rollback`, after "Fails and logs if there is no other release to fall back to.", add:

```markdown
The GC hub's Roll back button does not use this command. It goes to
`rollback_target`: the newest installed release *older* than the running one
that is not held. This command takes the most recently installed other
release, which after a re-stage can be a newer one.
```

- [ ] **Step 3: `CLAUDE.md`.** In "Persistent state files", after the `held-tags.json` bullet (it ends "(`hold_tag`/`_is_held` in `deploy/updater/updater.py`)."), add:

```markdown
- `releases.json` and `rollback-requested` / `rollback-accepted` / `rollback-refused` — **updater-side** as well, for the GC hub's Roll back button: `write_releases` rewrites `releases.json` every supervision tick (the running release and where a rollback would go: `rollback_target`), `honour_rollback_request` claims a request like `switch-requested`. COA Reviewer never writes a rollback request; `releases.json` in its data dir is harmless. See `DEPLOY-SETUP.md`, "GC hub v9.0.0 one-time step".
```

- [ ] **Step 4: Run the whole coa-reviewer suite.**

Run: `set -o pipefail; ~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider`
Expected: PASS, 0 failed (`1657 passed, 1 skipped` on ae66ad9's tree with this lane).

- [ ] **Step 5: Commit.**

```bash
git add DEPLOY-SETUP.md docs/UPDATER-FLAGS.md CLAUDE.md
git commit -m "updater: document releases.json and the rollback request (GC hub v9.0.0 one-time step)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 6: Critic, then merge.** Run the lane critic on this branch's diff (master §0). After it passes, merge `updater/rollback-request` into coa-reviewer `main` (fast-forward or PR, as Ryan prefers) and push it. **Do not tag** a coa-reviewer release: the updater is never deployed by a tag, and a tag would redeploy COA Reviewer for nothing. Remove the worktree afterwards: `git -C ~/Projects/coa-reviewer worktree remove ~/Projects/coa-reviewer-rollback`.

---

### Task V6: `rollback_request.py`, the files (gc-hub)

**Files:**
- Create: `rollback_request.py`
- Test: `tests/test_rollback_request.py`

- [ ] **Step 1: Write the failing tests.** Create `tests/test_rollback_request.py`:

```python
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
    """What updater._claim_marker does: rename, then fill in the outcome."""
    marker = data / "rollback-requested"
    doc = json.loads(marker.read_text(encoding="utf-8"))
    os.replace(marker, data / dest)
    (data / dest).write_text(json.dumps({**doc, **extra}), encoding="utf-8")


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


def test_a_half_claimed_outcome_reads_as_not_yet(tmp_path):
    (tmp_path / "rollback-accepted").write_text("", encoding="utf-8")
    assert rr.read_rollback_outcome(tmp_path) is None
    (tmp_path / "rollback-accepted").write_text('{"from": "v9.0.0", "to"', encoding="utf-8")
    assert rr.read_rollback_outcome(tmp_path) is None


def test_refused_wins_when_both_exist(tmp_path):
    (tmp_path / "rollback-accepted").write_text(json.dumps({"at": NOW}))
    (tmp_path / "rollback-refused").write_text(json.dumps({"at": NOW, "why": "x"}))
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


def test_watcher_takes_a_vanished_marker_as_taken(tmp_path):
    """The updater's claim fell back to deleting the marker (a Windows
    sharing violation on the rename): it may be switching, so not 'refused'."""
    _requested(tmp_path)
    sleep = Updater(tmp_path, 1, lambda d: (d / "rollback-requested").unlink())
    assert rr.await_rollback(tmp_path, NOW, pickup=60, poll=1, sleep=sleep) == ("taken", None)
    assert sleep.calls == rr.UNKNOWN_CLAIM_POLLS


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
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_rollback_request.py -q`
Expected: FAIL (collection error): `ModuleNotFoundError: No module named 'rollback_request'`.

- [ ] **Step 3: Implement.** Create `rollback_request.py`:

```python
"""The hub's half of "Roll back from the browser" (spec D18, plan §9b).

The updater on ASAPSV1 (coa-reviewer ``deploy/updater/updater.py``) writes
``<data>/releases.json`` every supervision tick (~20 s): the running release,
``previous`` (the newest installed release older than it that is not held,
or null), the installed and held tags, ``written_at`` and, after one, the
last rollback it carried out. Admin · Server > Roll back writes
``rollback-requested`` (``{"from", "to", "by", "at"}``); the updater claims it
by renaming it to ``rollback-accepted`` or ``rollback-refused`` (with
``why``), exactly like Restart & install's ``switch-requested``, and on
accept holds the running release and switches to ``to``. A request nobody
claims within ``PICKUP_SECONDS`` is withdrawn; the updater refuses anything
older than its own 45 s anyway.

Not in ``restart_update.py`` on purpose: that file is byte-identical to
coa-reviewer's latest release (CI checks it), and COA Reviewer has no
rollback button. Stdlib only, no Flask: tested on temp folders.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Callable, Optional, Tuple

import restart_update

logger = logging.getLogger("gc.rollback")

RELEASES_FILE = "releases.json"
ROLLBACK_FILE, ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE = (
    "rollback-requested", "rollback-accepted", "rollback-refused")
ROLLBACK_FILES = (ROLLBACK_FILE, ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE)
RELEASES_MAX_AGE_SECONDS = 120     # older: the updater isn't running (or is an old copy)
PICKUP_SECONDS = restart_update.PICKUP_SECONDS   # 60 s, above the updater's 45 s
POLL_SECONDS = 1.0
UNKNOWN_CLAIM_POLLS = 3            # marker gone, no outcome: the updater took it
WITHDRAW_ATTEMPTS = 5
MAX_FILE_BYTES = 64 * 1024
MAX_BY = 200

NO_UPDATER = ("The server's updater can't roll back from here yet "
              "(it needs the v9 copy, see DEPLOY.md).")
STALE = ("The server's updater hasn't checked in for over 2 minutes (it may be "
         "installing an update, or not running). Try again in a few minutes.")
NO_PREVIOUS = "No earlier version is installed on the server."

_TAG = re.compile(r"^v?\d+\.\d+\.\d+$", re.IGNORECASE)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _read_json(path: Path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def releases(data_dir, *, now: float) -> Optional[dict]:
    """``releases.json`` as the updater wrote it, plus ``age_seconds``; None
    when it is absent or not the updater's shape (``current`` a string,
    ``previous`` a ``vX.Y.Z`` tag or null, ``written_at`` a number)."""
    if data_dir is None:
        return None
    doc = _read_json(Path(data_dir) / RELEASES_FILE)
    if not isinstance(doc, dict):
        return None
    current, previous, written = doc.get("current"), doc.get("previous"), doc.get("written_at")
    if not isinstance(current, str) or not _num(written):
        return None
    if previous is not None and not (isinstance(previous, str) and _TAG.match(previous.strip())):
        return None
    return dict(doc, age_seconds=now - float(written))


def same_release(a, b) -> bool:
    """The updater's ``differs_from``, negated: trimmed, case-insensitive."""
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()


def rollback_available(rel: Optional[dict], current_version: str, *,
                       now: float) -> Tuple[Optional[str], Optional[str]]:
    """``(target tag, None)`` when Roll back can be offered, else ``(None,
    reason in plain words)``: no file (an old updater, or none), a file older
    than ``RELEASES_MAX_AGE_SECONDS``, an updater that sees another release
    running than this hub, or nothing older installed."""
    if rel is None:
        return None, NO_UPDATER
    age = now - float(rel["written_at"])
    if not -5.0 <= age <= RELEASES_MAX_AGE_SECONDS:
        return None, STALE
    if not same_release(rel.get("current"), current_version):
        return None, (f"The server's updater says {rel.get('current')} is running, but this "
                      f"hub is {current_version}. Wait a minute and reload this page.")
    previous = rel.get("previous")
    if not previous:
        return None, NO_PREVIOUS
    return previous.strip(), None


def confirm_matches(confirm, target) -> bool:
    """The typed confirmation names ``target``: case-insensitive, with or
    without the ``v`` ("v8.4.0", "8.4.0", "V8.4.0")."""
    if not isinstance(confirm, str) or not isinstance(target, str):
        return False

    def core(s: str) -> str:
        s = s.strip().casefold()
        return s[1:] if s.startswith("v") else s
    t = core(target)
    return bool(t) and core(confirm) == t


def rollback_pending(data_dir) -> bool:
    return (Path(data_dir) / ROLLBACK_FILE).exists()


def write_rollback_request(data_dir, *, from_tag: str, to_tag: str, by: str,
                           now: float) -> bool:
    """Ask the updater to roll back. False (and nothing written) if a
    request is already waiting: written with ``O_CREAT | O_EXCL`` straight
    at its final name, like ``restart_update.write_switch_request``. The
    outcome files of an earlier request are removed first, so they can never
    be read as this one's answer (``read_rollback_outcome`` also matches
    ``at``)."""
    data_dir = Path(data_dir)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("could not create %s: %s", data_dir, exc)
        return False
    if rollback_pending(data_dir):
        return False
    for name in (ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE):
        try:
            (data_dir / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("could not remove an old %s: %s", name, exc)
    payload = json.dumps({"from": from_tag, "to": to_tag, "by": str(by)[:MAX_BY],
                          "at": now}).encode("utf-8")
    path = data_dir / ROLLBACK_FILE
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    except OSError as exc:
        logger.warning("could not open %s: %s", path, exc)
        return False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
    except OSError as exc:
        logger.warning("could not write %s: %s", path, exc)
        try:
            path.unlink()
        except OSError:
            pass
        return False
    logger.warning("Rollback from %s to %s requested by %s", from_tag, to_tag, by)
    return True


def read_rollback_outcome(data_dir, *, at: Optional[float] = None) -> Optional[dict]:
    """``{"state": "accepted"|"refused", "from", "to", "by", "at", "why"?,
    ...}`` from the updater's claim, or None (not claimed yet, mid-claim, or
    an outcome for another request when ``at`` is given). Refused wins if
    both exist."""
    data_dir = Path(data_dir)
    for name, state in ((ROLLBACK_REFUSED_FILE, "refused"), (ROLLBACK_ACCEPTED_FILE, "accepted")):
        doc = _read_json(data_dir / name)
        if not isinstance(doc, dict):
            continue          # absent, or mid-claim (renamed, not filled in yet)
        if at is not None:
            theirs = doc.get("at")
            if not _num(theirs) or abs(float(theirs) - at) > 1e-3:
                continue
        return {**doc, "state": state}
    return None


def withdraw_rollback_request(data_dir) -> bool:
    """Take an unclaimed request back. True if it was still there."""
    try:
        (Path(data_dir) / ROLLBACK_FILE).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("could not withdraw the rollback request: %s", exc)
        return False
    return True


def clear_rollback_files(data_dir) -> int:
    """Remove the request and both outcomes (at start-up: a new process
    means whatever they describe already happened). Returns how many existed."""
    removed = 0
    for name in ROLLBACK_FILES:
        try:
            (Path(data_dir) / name).unlink()
            removed += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("could not remove %s: %s", name, exc)
    return removed


def _polls(seconds: float, poll: float) -> int:
    return max(1, int(round(seconds / max(poll, 1e-3))))


def _poll(data_dir: Path, at: float, polls: int, poll: float,
          sleep: Callable[[float], None]) -> Tuple[str, Optional[dict]]:
    missing = 0
    for _ in range(max(1, polls)):
        sleep(poll)
        outcome = read_rollback_outcome(data_dir, at=at)
        if outcome is not None:
            return outcome["state"], outcome
        missing = missing + 1 if not rollback_pending(data_dir) else 0
        if missing >= UNKNOWN_CLAIM_POLLS:
            return "taken", None
    return "unclaimed", None


def await_rollback(data_dir, at: float, *, pickup: float = PICKUP_SECONDS,
                   poll: float = POLL_SECONDS,
                   sleep: Callable[[float], None] = time.sleep) -> Tuple[str, Optional[dict]]:
    """Watch for the updater's answer to the request written at ``at``:
    ``("accepted"|"refused", outcome)``, ``("taken", None)`` when the marker
    went without an outcome (the updater may have it), or ``("unanswered",
    None)`` once an unclaimed request was withdrawn after ``pickup``
    seconds. Every wait goes through ``sleep`` (tests act as the updater
    there). Never raises for a missing file."""
    data_dir = Path(data_dir)
    verdict, outcome = _poll(data_dir, at, _polls(pickup, poll), poll, sleep)
    if verdict != "unclaimed":
        return verdict, outcome
    for _ in range(WITHDRAW_ATTEMPTS):
        if withdraw_rollback_request(data_dir):
            logger.warning("The server's updater did not take the rollback request within "
                           "%.0f s; withdrawn (is updater.py the v9 copy, and running?)", pickup)
            return "unanswered", None
        if not rollback_pending(data_dir):          # claimed as we withdrew it
            verdict, outcome = _poll(data_dir, at, UNKNOWN_CLAIM_POLLS + 2, poll, sleep)
            return ("taken", None) if verdict == "unclaimed" else (verdict, outcome)
        sleep(poll)
    # Stuck in place (could not be removed). It is over a minute old, so the
    # updater refuses it as stale: nobody acts on it.
    logger.error("Could not withdraw the unclaimed rollback request; the updater will "
                 "refuse it as stale")
    return "unanswered", None
```

- [ ] **Step 4: Run them and watch them pass.**

Run: `python -m pytest -p no:cacheprovider tests/test_rollback_request.py -q`
Expected: PASS, `44 passed`.

- [ ] **Step 5: Commit.**

```bash
git add rollback_request.py tests/test_rollback_request.py
git commit -m "v9 V: rollback_request, the hub's half of the updater's rollback files" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V7: `rollback_api.py`, the two routes (gc-hub)

**Files:**
- Create: `rollback_api.py`
- Test: `tests/test_rollback_api.py`

- [ ] **Step 1: Write the failing tests.** Create `tests/test_rollback_api.py` (bare Flask with the Blueprint, the admin password set up as in `tests/test_hub_control.py`, every app hook a recorder, the watcher captured and run by hand with a `sleep` that plays the updater):

```python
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
        self.sleeps = 0

    def claim(self):
        self.calls.append("claim")
        if self.claimed:
            return False
        self.claimed = True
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
    marker = data / "rollback-requested"
    doc = json.loads(marker.read_text(encoding="utf-8"))
    os.replace(marker, data / dest)
    (data / dest).write_text(json.dumps({**doc, **extra}), encoding="utf-8")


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
])
def test_post_409_when_not_available(env, setup, reason):
    setup(env["data"])
    code, body = _post(env)
    assert code == 409 and body["reason"] == "not-available"
    assert body["error"].startswith(reason)
    assert not (env["data"] / "rollback-requested").exists()
    assert env["hooks"].calls == []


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
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_rollback_api.py -q`
Expected: FAIL (collection error): `ModuleNotFoundError: No module named 'rollback_api'`.

- [ ] **Step 3: Implement.** Create `rollback_api.py`:

```python
"""Admin · Server > Roll back (spec D18, plan §9b): put the previous release
back from the browser. The updater on ASAPSV1 does the switch; this module
asks it (``rollback_request``) and reports what it said.

    GET  /api/admin/hub/rollback   (session)
         → {current, target, reason, busy, blocked, sequences, pending,
            outcome, last_rollback, pid}
    POST /api/admin/hub/rollback   {password, confirm, force?} (admin)
         → 202 {state: "requested", target}
         → 409 {error, reason}: "not-available" (with the reason in words),
           "pending", "busy"/"blocked" (with the lists, like /api/restart),
           "restarting"
         → 400 {error, reason: "confirm"}: ``confirm`` is not the target's
           version (case-insensitive, with or without the v)

A request claims this process's one restart (``app._claim_restart``), so no
admin job starts and the 3 AM restart waits while the updater decides. A
watcher thread then waits for the updater's answer: accepted (or taken) →
the hub's threads are stopped and the updater kills this process as it
switches; if it is still running ``ACCEPTED_WAIT_SECONDS`` later it exits
and the updater starts it again. Refused or unanswered (withdrawn after
``rollback_request.PICKUP_SECONDS``) → the restart claim is released and the
page shows why. An active sequence does not block a rollback; the page's
confirmation names each GC running one.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

from flask import Blueprint, jsonify

import admin_auth
import ingest_api
import paths
import rollback_request
import store
import version
import web_auth

LOGGER = logging.getLogger("gc.rollback")

bp = Blueprint("rollback_api", __name__)

ROLLBACK_PATH = "/api/admin/hub/rollback"
ACCEPTED_WAIT_SECONDS = 45.0        # restart_policy.ACCEPTED_WAIT_SECONDS
LAST_ROLLBACK_SHOW_SECONDS = 3600   # the updater's last_rollback is shown for an hour
ACTIVE_SEQUENCE_STATES = ("starting", "running", "paused")


def _start_thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True, name="await-rollback").start()


def _default_busy() -> list:
    import hub_control
    return hub_control.busy_reasons(export_pass=False)


def _default_blocked() -> list:
    import hub_control
    return hub_control.blocking_reasons()


def active_sequences(db=None) -> Optional[list]:
    """``[{instrument, name, state}]`` for every sequence that is starting,
    running or paused (schema v5), ``[]`` before v5 (no table), None when
    the store can't be read (the page then says it could not check)."""
    try:
        with store.connection(db if db is not None else admin_auth.hub_db()) as conn:
            rows = conn.execute(
                "SELECT s.instrument_id, COALESCE(i.name, s.instrument_id), s.state "
                "FROM sequences s LEFT JOIN instruments i ON i.id = s.instrument_id "
                "WHERE s.state IN (?, ?, ?) ORDER BY s.instrument_id",
                ACTIVE_SEQUENCE_STATES).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        LOGGER.warning("Could not read the active sequences: %s", exc)
        return None
    except Exception:  # noqa: BLE001 - the page says it could not check
        LOGGER.exception("Could not read the active sequences")
        return None
    return [{"instrument": r[0], "name": r[1], "state": r[2]} for r in rows]


_DEFAULTS = {
    "claim_restart": lambda: True,
    "release_restart": lambda: None,
    "on_taken": lambda: None,
    "restart": lambda reason: None,
    "busy": _default_busy,
    "blocked": _default_blocked,
    "sequences": active_sequences,
    "start_thread": _start_thread,
    "sleep": time.sleep,
}
_hooks: dict = dict(_DEFAULTS)
_lock = threading.Lock()
_state: dict = {"active": False, "target": None, "at": None, "outcome": None}


def configure(**hooks: Any) -> None:
    """``app.py`` wires: ``claim_restart`` (→ bool), ``release_restart``,
    ``on_taken`` (stop the hub's threads), ``restart(reason)`` (exit so the
    updater relaunches), ``busy``/``blocked`` (→ lists, hub_control's), and
    tests also ``sequences``, ``start_thread(fn)``, ``sleep``."""
    unknown = set(hooks) - set(_DEFAULTS)
    if unknown:
        raise TypeError(f"unknown hooks: {sorted(unknown)}")
    _hooks.update({k: v for k, v in hooks.items() if v is not None})


def reset() -> None:
    """Tests: default hooks and no request."""
    _hooks.clear()
    _hooks.update(_DEFAULTS)
    with _lock:
        _state.update(active=False, target=None, at=None, outcome=None)


def _call(name: str, *args):
    try:
        return _hooks[name](*args)
    except Exception:  # noqa: BLE001 - a hook never breaks the route or the watcher
        LOGGER.exception("rollback hook %s failed", name)
        return None


def _list(name: str) -> list:
    got = _call(name)
    return [str(x) for x in got] if isinstance(got, list) else []


def _last_rollback(rel: Optional[dict], now: float) -> Optional[dict]:
    last = (rel or {}).get("last_rollback")
    if not isinstance(last, dict):
        return None
    at = last.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool) or \
            not 0 <= now - at <= LAST_ROLLBACK_SHOW_SECONDS:
        return None
    return {"from": str(last.get("from") or ""), "to": str(last.get("to") or ""),
            "ok": last.get("ok") is True}


def view(*, now: Optional[float] = None) -> dict:
    """What Admin · Server shows (the GET's answer)."""
    now = time.time() if now is None else now
    data = paths.data_dir()
    rel = rollback_request.releases(data, now=now)
    current = version.APP_VERSION
    target, reason = rollback_request.rollback_available(rel, current, now=now)
    with _lock:
        pending = bool(_state["active"]) or (
            data is not None and rollback_request.rollback_pending(data))
        outcome = dict(_state["outcome"]) if _state["outcome"] else None
    return {"current": current, "target": target, "reason": reason,
            "busy": _list("busy"), "blocked": _list("blocked"),
            "sequences": _call("sequences"), "pending": pending, "outcome": outcome,
            "last_rollback": _last_rollback(rel, now), "pid": os.getpid()}


def _refuse(status: int, error: str, reason: str, **extra):
    return jsonify({"error": error, "reason": reason, **extra}), status


@bp.route(ROLLBACK_PATH, methods=["GET"])
def rollback_status():
    resp = jsonify(view())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route(ROLLBACK_PATH, methods=["POST"])
def rollback_start():
    body, err = ingest_api._admin_body()
    if err is not None:
        return err
    now = time.time()
    v = view(now=now)
    target = v["target"]
    if target is None:
        return _refuse(409, v["reason"], "not-available")
    if v["pending"]:
        return _refuse(409, "A rollback is already waiting for the server's updater.", "pending")
    if not rollback_request.confirm_matches(body.get("confirm"), target):
        return _refuse(400, f"Type {target} to confirm.", "confirm")
    busy, blocked = v["busy"], v["blocked"]
    if blocked:
        return _refuse(409, "Roll back is not possible now: " + "; ".join(blocked) + ".",
                       "blocked", busy=busy, blocked=blocked)
    if busy and body.get("force") is not True:
        return _refuse(409, "The hub is busy: " + "; ".join(busy) + ". Roll back anyway "
                       "(force), or wait.", "busy", busy=busy, blocked=[])
    data = paths.data_dir()
    by = web_auth.actor()
    with _lock:
        if _state["active"] or rollback_request.rollback_pending(data):
            return _refuse(409, "A rollback is already waiting for the server's updater.",
                           "pending")
        if _call("claim_restart") is not True:
            return _refuse(409, "The hub is already restarting; try again when it is back.",
                           "restarting")
        if not rollback_request.write_rollback_request(data, from_tag=v["current"], to_tag=target,
                                                       by=by, now=now):
            _call("release_restart")
            return _refuse(409, "A rollback is already waiting for the server's updater.",
                           "pending")
        _state.update(active=True, target=target, at=now, outcome=None)
    if busy:
        LOGGER.warning("Rollback to %s forced by %s while: %s", target, by, "; ".join(busy))
    _hooks["start_thread"](lambda: watch(data, now, target))
    return jsonify({"state": "requested", "target": target}), 202


def watch(data_dir, at: float, target: str) -> str:
    """The watcher thread: wait for the updater's answer and act on it.
    Returns the verdict (for tests)."""
    try:
        verdict, outcome = rollback_request.await_rollback(data_dir, at, sleep=_hooks["sleep"])
    except Exception:  # noqa: BLE001 - decide from what is on disk
        LOGGER.exception("The rollback watcher failed")
        still_ours = (rollback_request.withdraw_rollback_request(data_dir)
                      or rollback_request.rollback_pending(data_dir))
        verdict, outcome = ("unanswered" if still_ours else "taken"), None
    public = {"state": verdict, "to": target}
    if verdict == "refused":
        public["why"] = str((outcome or {}).get("why") or "no reason given")[:300]
    taken = verdict in ("accepted", "taken")
    with _lock:
        _state.update(active=taken, outcome=public)
    if not taken:
        LOGGER.warning("Rollback to %s not done: %s%s", target, verdict,
                       f" ({public['why']})" if "why" in public else "")
        _call("release_restart")
        return verdict
    LOGGER.warning("The server's updater took the rollback to %s; stopping the hub", target)
    _call("on_taken")
    _hooks["sleep"](ACCEPTED_WAIT_SECONDS)
    LOGGER.error("Still running %.0f s after the updater took the rollback to %s; exiting so "
                 "the updater starts the hub again", ACCEPTED_WAIT_SECONDS, target)
    _call("restart", f"rollback to {target} not carried out")
    return verdict
```

- [ ] **Step 4: Run them and watch them pass.**

Run: `python -m pytest -p no:cacheprovider tests/test_rollback_api.py tests/test_rollback_request.py -q`
Expected: PASS, `75 passed`.

- [ ] **Step 5: Commit.**

```bash
git add rollback_api.py tests/test_rollback_api.py
git commit -m "v9 V: GET/POST /api/admin/hub/rollback (Blueprint, typed confirm, busy like Restart)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V8: Wire it into app.py; the route-fate row (gc-hub)

**Files:**
- Modify: `app.py`, `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md`
- Test: `tests/test_rollback_boot.py`; `tests/test_route_fates.py` (unchanged, reads the table)

- [ ] **Step 1: Write the failing tests.** Create `tests/test_rollback_boot.py`:

```python
"""Roll back, booted (spec D18): app.py's wiring of ``rollback_api``.

The real app.py in a subprocess (never ``import app``), started through
runpy with ``version.APP_VERSION`` set (a checkout reports "dev") and
``rollback_api.ACCEPTED_WAIT_SECONDS`` short; the test plays the updater on
the data folder.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

from bootapp import booted, get, post, setup_admin, sign_in, wait_for  # noqa: E402

PATH = "/api/admin/hub/rollback"


def _boot_as(tag: str):
    code = ("import sys, runpy, version, rollback_api; "
            f"version.APP_VERSION = {tag!r}; rollback_api.ACCEPTED_WAIT_SECONDS = 4.0; "
            "sys.argv = ['app.py', '--no-tray']; runpy.run_path('app.py', run_name='__main__')")
    return [sys.executable, "-c", code]


def _releases(data: Path, current="v9.0.0", previous="v8.4.0"):
    (data / "releases.json").write_text(json.dumps({
        "current": current, "previous": previous, "installed": [current, previous],
        "held": [], "written_at": time.time(), "updater": 2}), encoding="utf-8")


def _claim(data: Path, dest: str, extra: dict) -> None:
    marker = data / "rollback-requested"
    doc = json.loads(marker.read_text(encoding="utf-8"))
    os.replace(marker, data / dest)
    (data / dest).write_text(json.dumps({**doc, **extra}), encoding="utf-8")


def test_leftover_rollback_files_are_cleared_at_boot():
    with tempfile.TemporaryDirectory() as t:
        data = Path(t, "data")
        data.mkdir()
        for n in ("rollback-requested", "rollback-accepted", "rollback-refused"):
            (data / n).write_text(json.dumps({"from": "v9.0.0", "to": "v8.4.0", "at": 1.0}))
        with booted(Path(t)) as (port, _proc, data, _home):
            assert wait_for(lambda: not any((data / n).exists() for n in (
                "rollback-requested", "rollback-accepted", "rollback-refused")), timeout=10)


def test_routes_need_a_session_and_the_get_says_why_not():
    with tempfile.TemporaryDirectory() as t:
        with booted(Path(t)) as (port, _proc, data, _home):
            assert get(port, PATH, auth=False)[0] == 401
            assert post(port, PATH, {"confirm": "v8.4.0"}, auth=False)[0] == 401
            code, body = get(port, PATH)
            assert code == 200 and body["current"] == "dev" and body["target"] is None
            assert "needs the v9 copy" in body["reason"]


def test_refused_then_accepted_end_to_end():
    with tempfile.TemporaryDirectory() as t:
        with booted(Path(t), cmd=_boot_as("v9.0.0")) as (port, proc, data, _home):
            sign_in(port, data)
            pw = setup_admin(port, data)
            _releases(data)
            code, body = get(port, PATH)
            assert (code, body["target"], body["pending"]) == (200, "v8.4.0", False)

            # refused: the outcome is shown, the restart claim is given back
            code, body = post(port, PATH, {"password": pw, "confirm": "8.4.0"})
            assert (code, body) == (202, {"state": "requested", "target": "v8.4.0"})
            req = json.loads((data / "rollback-requested").read_text(encoding="utf-8"))
            assert (req["from"], req["to"]) == ("v9.0.0", "v8.4.0")
            assert req["by"].startswith("Test Operator (")
            assert get(port, PATH)[1]["pending"] is True
            _claim(data, "rollback-refused", {"why": "app is paused"})
            assert wait_for(lambda: (get(port, PATH)[1]["outcome"] or {}).get("state")
                            == "refused", timeout=10)
            assert get(port, PATH)[1]["outcome"]["why"] == "app is paused"

            # accepted: the hub stops and, not killed by the (fake) updater, exits
            _releases(data)
            code, body = post(port, PATH, {"password": pw, "confirm": "V8.4.0"})
            assert code == 202
            _claim(data, "rollback-accepted", {"accepted_at": time.time()})
            assert wait_for(lambda: (get(port, PATH, timeout=1)[1]["outcome"] or {})
                            .get("state") == "accepted", timeout=10)
            proc.wait(timeout=30)
            assert proc.returncode == 0
```

And in `docs/superpowers/plans/2026-09-28-phase2-T4-routes.md`, between the route-fate markers, right after the row `` | `/api/restart` | POST | unchanged | local | | ``, add this row (one line; no `|` inside the notes):

```markdown
| `/api/admin/hub/rollback` | GET, POST | new | session | v9.0 lane V `rollback_api` (spec D18): GET → `{current, target, reason, busy, blocked, sequences, pending, outcome, last_rollback, pid}` from the updater's `releases.json`; POST admin password `{password, confirm, force?}` (`confirm` = the target version, case-insensitive, with or without the v) writes the updater's `rollback-requested` → 202 `{state: "requested", target}`; 409 `{error, reason}` not available, pending, busy or blocked (as `/api/restart`), restarting; 400 wrong confirm |
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_rollback_boot.py tests/test_route_fates.py -q`
Expected: FAIL, `4 failed`: `test_leftover_rollback_files_are_cleared_at_boot` (`assert False`: the files stay), `test_routes_need_a_session_and_the_get_says_why_not` (`assert (404 == 200)`), `test_refused_then_accepted_end_to_end`, and `test_registered_routes_equal_the_table` ("Items in the second set but not the first: ('/api/admin/hub/rollback', ...)").

- [ ] **Step 3: Implement the four app.py edits.**

(a) With the other module imports at the top, after `import restart_update`, add:

```python
import rollback_request
```

(b) After the line `import results_pages; app.register_blueprint(results_pages.bp)  # noqa: E402,E702 (v5.0 lane R: /results, /settings, /help)`, add:

```python
import rollback_api; app.register_blueprint(rollback_api.bp)  # noqa: E402,E702 (v9.0 lane V: Roll back, spec D18)
```

(c) In `_tidy_switch_files`, replace

```python
        removed = restart_update.clear_switch_files(data_dir)
        if removed:
            LOGGER.warning("Removed %d leftover switch file(s) — a new process means "
                           "the restart already happened", removed)
```

with

```python
        removed = (restart_update.clear_switch_files(data_dir)
                   + rollback_request.clear_rollback_files(data_dir))
        if removed:
            LOGGER.warning("Removed %d leftover switch/rollback file(s) — a new process "
                           "means the restart already happened", removed)
```

(d) After the line `hub_admin.set_restart_claimed(lambda: _restart_claimed)`, add:

```python


def _release_restart() -> None:
    """Give back a claimed restart that is not happening after all: a
    rollback the updater refused, or never answered (rollback_api)."""
    global _restart_claimed
    with _restart_lock:
        _restart_claimed = False


# v9.0 lane V (spec D18): Admin · Server > Roll back. A request holds this
# process's one restart while the updater decides; when the updater takes it
# the hub's threads stop (as for Restart & install) and the updater kills us.
rollback_api.configure(claim_restart=_claim_restart, release_restart=_release_restart,
                       on_taken=_stop_hub, restart=_do_restart,
                       busy=lambda: hub_control.busy_reasons(export_pass=False),
                       blocked=hub_control.blocking_reasons)
```

- [ ] **Step 4: Run them and watch them pass.**

Run: `python -m pytest -p no:cacheprovider tests/test_rollback_boot.py tests/test_route_fates.py tests/test_restart_update.py tests/test_restart_guard.py -q`
Expected: PASS, 0 failed.

- [ ] **Step 5: Commit.**

```bash
git add app.py tests/test_rollback_boot.py docs/superpowers/plans/2026-09-28-phase2-T4-routes.md
git commit -m "v9 V: app.py wires Roll back to the restart claim; start-up clears the rollback files" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V9: `static/js/rollback.js`, the page's words and rules (gc-hub)

**Files:**
- Create: `static/js/rollback.js`
- Test: `tests/js/rollback.test.js`; Modify: `tests/js/run.js`

- [ ] **Step 1: Write the failing test.** Create `tests/js/rollback.test.js`:

```javascript
// Admin · Server > Roll back (v9.0 lane V, spec D18): the button's state,
// the confirmation's words and the typed-version rule (the same cases as
// tests/test_rollback_request.py::test_confirm_matches).
const R = require('../../static/js/rollback.js');

const S = (over) => Object.assign({ current: 'v9.0.0', target: 'v8.4.0', reason: null, busy: [], blocked: [],
    sequences: [], pending: false, outcome: null, last_rollback: null, pid: 42 }, over || {});

module.exports = (t) => {
    // confirmMatches mirrors the server
    for (const typed of ['v8.4.0', '8.4.0', 'V8.4.0', '  v8.4.0 ']) t.eq(R.confirmMatches(typed, 'v8.4.0'), true);
    for (const typed of ['8.4', 'v8.4.1', 'vv8.4.0', '', null, 840, 'v9.0.0']) t.eq(R.confirmMatches(typed, 'v8.4.0'), false);
    t.eq(R.confirmMatches('', ''), false);
    t.eq(R.confirmMatches('v', 'v'), false);
    t.eq(R.confirmMatches('v8.4.0', null), false);

    // the button
    t.eq(R.view(S()), { label: 'Roll back to v8.4.0…', disabled: false, note: '', kind: '' });
    const off = R.view(S({ target: null, reason: "The server's updater can't roll back from here yet (it needs the v9 copy, see DEPLOY.md)." }));
    t.eq(off.disabled, true);
    t.eq(off.label, 'Roll back…');
    t.eq(off.note.includes('needs the v9 copy'), true);
    t.eq(R.view(null).disabled, true);
    t.eq(R.view(null).kind, 'err');
    const waiting = R.view(S({ pending: true }));
    t.eq([waiting.disabled, waiting.note.includes('Waiting for its answer')], [true, true]);
    const going = R.view(S({ pending: true, outcome: { state: 'accepted', to: 'v8.4.0' } }));
    t.eq([going.disabled, going.kind], [true, 'ok']);
    t.eq(going.note.startsWith('Rolling back: the hub restarts as v8.4.0 within a minute'), true);
    const refused = R.view(S({ outcome: { state: 'refused', to: 'v8.4.0', why: 'app is paused' } }));
    t.eq([refused.disabled, refused.kind], [false, 'err']);
    t.eq(refused.note, "The server's updater refused the rollback: app is paused. Nothing changed.");
    const unanswered = R.view(S({ outcome: { state: 'unanswered', to: 'v8.4.0' } }));
    t.eq(unanswered.note.includes("didn't answer within a minute"), true);
    t.eq(unanswered.note.includes('Roll back from the browser'), true);
    // refused, and now nothing to roll back to: both said
    const both = R.view(S({ target: null, reason: 'No earlier version is installed on the server.',
        outcome: { state: 'refused', to: 'v8.4.0', why: 'x' } }));
    t.eq(both.disabled, true);
    t.eq(both.note.endsWith('No earlier version is installed on the server.'), true);
    // a recent rollback that did not work is said once the page is back
    t.eq(R.view(S({ target: 'v8.3.0', last_rollback: { from: 'v9.0.0', to: 'v8.4.0', ok: false } })).note,
        'The last rollback, to v8.4.0, did not work: the server went back to v9.0.0. See updater.log on ASAPSV1.');
    t.eq(R.lastRollbackText({ from: 'v9.0.1', to: 'v9.0.0', ok: true }), 'Rolled back from v9.0.1 to v9.0.0 in the last hour.');
    t.eq(R.lastRollbackText(null), '');

    // the confirmation names each GC with an active sequence
    const c = R.confirmText(S({ sequences: [{ instrument: 'gc2', name: 'GC-2', state: 'running' },
        { instrument: 'gc1', name: 'GC-1', state: 'paused' }] }));
    t.eq(c.intro, 'Roll back the hub from v9.0.0 to v8.4.0?');
    t.eq(c.typeLabel, 'Type v8.4.0 to confirm');
    t.eq(c.goLabel, 'Roll back to v8.4.0');
    t.eq(c.items.length, 4);
    t.eq(c.items[2], 'GC-2 is running a sequence: it stops after the run in progress.');
    t.eq(c.items[3], 'GC-1 has a paused sequence: it stays paused.');
    t.eq(c.items[1].includes("held, so it won't install itself again"), true);
    t.eq(R.confirmText(S({ sequences: null })).items[2], 'Could not check whether a GC is running a sequence.');
    t.eq(R.confirmText(S()).items.length, 2);

    // busy work: like Restart, a purge can't be forced
    t.eq(R.busyPrompt(S()), null);
    t.eq(R.busyPrompt(S({ busy: ['a QBench upload is running'] })).canForce, true);
    const purge = R.busyPrompt(S({ busy: ['a purge'], blocked: ['a purge of gc1 is running'] }));
    t.eq([purge.canForce, purge.items], [false, ['a purge of gc1 is running']]);

    // once /healthz answers from a new process
    t.eq(R.backText('v9.0.0', 'v8.4.0', 'v8.4.0'), 'Back up on v8.4.0. Reloading…');
    t.eq(R.backText('v9.0.0', 'v8.4.0', 'v9.0.0'), 'The hub came back on v9.0.0: the rollback did not take. Reloading…');
    t.eq(R.backText('v9.0.0', 'v8.4.0', 'v8.3.0'), 'The hub is back on v8.3.0. Reloading…');
};
```

In `tests/js/run.js`, add `'./rollback.test.js'` as the last item of the `const tests = [...]` array.

- [ ] **Step 2: Run it and watch it fail.**

Run: `node tests/js/run.js`
Expected: FAIL (exit 1): `FAIL ./rollback.test.js` with `Cannot find module '../../static/js/rollback.js'`.

- [ ] **Step 3: Implement.** Create `static/js/rollback.js`:

```javascript
/* Pure, DOM-free wording and rules for Admin · Server > Roll back (v9.0
   lane V, spec D18) — shared by the browser (window.GCRollback) and the
   Node tests. ``s`` is GET /api/admin/hub/rollback's answer: {current,
   target, reason, busy, blocked, sequences, pending, outcome, last_rollback,
   pid}. confirmMatches mirrors rollback_request.confirm_matches. */
(function (root) {
    'use strict';

    function core(v) {
        const s = String(v == null ? '' : v).trim().toLowerCase();
        return s.charAt(0) === 'v' ? s.slice(1) : s;
    }

    /** The typed version names the target: any case, with or without the v. */
    function confirmMatches(typed, target) {
        if (typeof typed !== 'string' || typeof target !== 'string') return false;
        const t = core(target);
        return t !== '' && core(typed) === t;
    }

    /** One line for what the updater did with the request. */
    function outcomeText(o) {
        if (!o) return '';
        const to = o.to || 'the previous version';
        if (o.state === 'accepted') {
            return `Rolling back: the hub restarts as ${to} within a minute. This page reconnects by itself.`;
        }
        if (o.state === 'taken') {
            return `The server's updater took the request: the hub restarts as ${to} within a minute.`;
        }
        if (o.state === 'refused') {
            return `The server's updater refused the rollback: ${o.why || 'no reason given'}. Nothing changed.`;
        }
        if (o.state === 'unanswered') {
            return "The server's updater didn't answer within a minute, so the request was withdrawn and " +
                'nothing changed. It may be installing an update (try again in a few minutes), or it is an ' +
                'older copy that cannot roll back (DEPLOY.md, "Roll back from the browser").';
        }
        return '';
    }

    /** A rollback the updater carried out in the last hour, in words. */
    function lastRollbackText(last) {
        if (!last || !last.to) return '';
        if (last.ok) return `Rolled back from ${last.from} to ${last.to} in the last hour.`;
        return `The last rollback, to ${last.to}, did not work: the server went back to ${last.from}. ` +
            'See updater.log on ASAPSV1.';
    }

    function taken(s) {
        const o = s && s.outcome;
        return !!(o && (o.state === 'accepted' || o.state === 'taken'));
    }

    /** The button and the line beside it: {label, disabled, note, kind}. */
    function view(s) {
        if (!s) {
            return { label: 'Roll back…', disabled: true, kind: 'err',
                note: 'Could not ask the hub whether it can roll back. Reload the page to try again.' };
        }
        const label = s.target ? `Roll back to ${s.target}…` : 'Roll back…';
        if (taken(s)) return { label, disabled: true, note: outcomeText(s.outcome), kind: 'ok' };
        if (s.pending) {
            return { label, disabled: true, kind: '',
                note: "Asked the server's updater. Waiting for its answer (up to a minute)…" };
        }
        const o = s.outcome && (s.outcome.state === 'refused' || s.outcome.state === 'unanswered')
            ? outcomeText(s.outcome) : '';
        if (!s.target) {
            return { label, disabled: true, note: o ? `${o} ${s.reason || ''}`.trim() : (s.reason || ''),
                kind: o ? 'err' : '' };
        }
        if (o) return { label, disabled: false, note: o, kind: 'err' };
        return { label, disabled: false, note: lastRollbackText(s.last_rollback), kind: '' };
    }

    const SEQUENCE_WORDS = {
        starting: (n) => `${n} is starting a sequence: it stops after the run in progress.`,
        running: (n) => `${n} is running a sequence: it stops after the run in progress.`,
        paused: (n) => `${n} has a paused sequence: it stays paused.`,
    };

    /** The inline confirmation: {intro, items, typeLabel, goLabel}. */
    function confirmText(s) {
        const items = [
            'Everyone using the hub is disconnected for about a minute; pages reconnect by themselves.',
            `${s.current} stays on the server but is held, so it won't install itself again. ` +
                'To go forward later, release a new version.',
        ];
        if (s.sequences === null || s.sequences === undefined) {
            items.push('Could not check whether a GC is running a sequence.');
        } else {
            for (const q of s.sequences) {
                const words = SEQUENCE_WORDS[q.state] || SEQUENCE_WORDS.running;
                items.push(words(q.name || q.instrument));
            }
        }
        return { intro: `Roll back the hub from ${s.current} to ${s.target}?`, items,
            typeLabel: `Type ${s.target} to confirm`, goLabel: `Roll back to ${s.target}` };
    }

    /** Background work a rollback would cut short: null, or {canForce,
        text, items} (a purge can't be forced, like Restart). */
    function busyPrompt(s) {
        const blocked = (s && s.blocked) || [];
        const busy = (s && s.busy) || [];
        if (blocked.length) {
            return { canForce: false, items: blocked,
                text: 'Roll back is not possible now. This cannot be overridden; try again when it has finished:' };
        }
        if (busy.length) {
            return { canForce: true, items: busy, text: 'The hub is busy. Rolling back now cuts this short:' };
        }
        return null;
    }

    /** After the updater took it: what to say once /healthz answers from
        a new process (``newVersion``). */
    function backText(oldVersion, target, newVersion) {
        const v = String(newVersion || '').trim();
        if (core(v) === core(target)) return `Back up on ${v}. Reloading…`;
        if (core(v) === core(oldVersion)) return `The hub came back on ${v}: the rollback did not take. Reloading…`;
        return `The hub is back on ${v}. Reloading…`;
    }

    const api = { confirmMatches, outcomeText, lastRollbackText, view, confirmText, busyPrompt, backText };
    root.GCRollback = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
```

- [ ] **Step 4: Run it and watch it pass.**

Run: `node tests/js/run.js`
Expected: PASS, every line `PASS`, including `PASS ./rollback.test.js`; exit 0.

- [ ] **Step 5: Commit.**

```bash
git add static/js/rollback.js tests/js/rollback.test.js tests/js/run.js
git commit -m "v9 V: rollback.js, the Roll back button's state and words (node-tested)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V10: The button in Admin · Server (gc-hub)

**Files:**
- Create: `static/js/admin_rollback.js`
- Modify: `templates/hub_admin.html`, `static/css/admin.css`
- Test: `tests/test_ui_rollback_smoke.py`

- [ ] **Step 1: Write the failing Selenium smoke.** Create `tests/test_ui_rollback_smoke.py`:

```python
"""v9.0 lane V in a real browser: Admin · Server > Roll back (spec D18).

* without the updater's ``releases.json`` the button is disabled and says
  why in plain words;
* with it, in both themes at 1366x768 and 1440x900: the button names the
  version, the inline confirmation lists what happens and the GC running a
  sequence, and Roll back stays disabled until the version is typed (any
  case, with or without the v); the page keeps the shell's checks (no
  sideways scroll, nothing under the version badge, WCAG AA);
* unlocked, a rollback request is written for the updater; the test plays
  the updater refusing it and the page says why and offers the button again.

The hub runs as a checkout ("dev", like the other smoke tests: a longer
version string in the badge is not what this test checks), so the updater's
file says ``current: "dev"``. Skipped when selenium or a Chrome/chromedriver
can't be started.
Screenshots go to ``GC_UI_SHOTS`` when it is set.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden", TESTS / "import_history"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")
pytest.importorskip("selenium.webdriver")

import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, setup_admin  # noqa: E402
from test_rollback_boot import _claim, _releases  # noqa: E402
from test_ui_setup_pages_smoke import SIZES, THEMES, _driver, _errors, _js, _open, _wait  # noqa: E402
from test_ui_shell_admin_smoke import _frame_checks, _shot  # noqa: E402


def _text(drv, el_id):
    return _js(drv, "return document.getElementById(arguments[0]).textContent;", el_id)


def _button(drv):
    return _js(drv, "const b = document.getElementById('btn-rollback');"
                    "return [b.textContent, b.disabled];")


def _running_sequence(data: Path) -> str:
    """A running sequence on the first instrument, straight into the store
    (schema v5's table; created here only before lane S has merged)."""
    conn = sqlite3.connect(data / "gc.db")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS sequences(id INTEGER PRIMARY KEY, "
                     "instrument_id TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL)")
        iid, name = conn.execute("SELECT id, name FROM instruments ORDER BY id LIMIT 1").fetchone()
        conn.execute("INSERT INTO sequences(instrument_id, state, created_at) "
                     "VALUES (?, 'running', '2026-12-02T10:00:00+00:00')", (iid,))
        conn.commit()
    finally:
        conn.close()
    return name


def test_roll_back_in_admin_server(tmp_path):
    ui_setup_demo.build(tmp_path)          # the hub the other admin smoke tests use
    with booted(tmp_path) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            # ── no releases.json: disabled, with the reason
            _open(drv, port, "/admin/hub#server", "light", (1440, 900))
            assert _wait(lambda: "needs the v9 copy" in _text(drv, "rollback-msg"))
            assert _button(drv) == ["Roll back…", True]

            # ── the updater's file: the button, the confirmation, the typed version
            gc_name = _running_sequence(data)
            for theme in THEMES:
                for size in SIZES:
                    _releases(data, current="dev")
                    _open(drv, port, "/admin/hub#server", theme, size)
                    assert _wait(lambda: _button(drv) == ["Roll back to v8.4.0…", False]), _button(drv)
                    drv.find_element("id", "btn-rollback").click()
                    assert _wait(lambda: not _js(drv, "return document.getElementById('rollback-confirm').hidden;"))
                    assert _text(drv, "rollback-text") == "Roll back the hub from dev to v8.4.0?"
                    facts = _js(drv, "return Array.from(document.querySelectorAll('#rollback-facts li'))"
                                     ".map(li => li.textContent);")
                    assert f"{gc_name} is running a sequence: it stops after the run in progress." in facts
                    assert _text(drv, "rollback-type-label") == "Type v8.4.0 to confirm"
                    go = lambda: _js(drv, "return document.getElementById('btn-rollback-go').disabled;")  # noqa: E731
                    assert go() is True
                    field = drv.find_element("id", "rollback-typed")
                    assert _js(drv, "return document.activeElement.id;") == "rollback-typed"
                    field.send_keys("8.4")
                    assert go() is True
                    field.clear()
                    field.send_keys("V8.4.0")
                    assert _wait(lambda: go() is False)
                    time.sleep(0.3)
                    _frame_checks(drv, theme, size[0], "admin rollback")
                    if size == (1440, 900):
                        _js(drv, "document.getElementById('server').scrollIntoView();")
                        _shot(drv, f"admin-rollback{'' if theme == 'light' else '-dark'}.png")
                    drv.find_element("id", "btn-rollback-cancel").click()
                    assert _js(drv, "return document.getElementById('rollback-confirm').hidden;")

            # ── unlocked: the request, then the updater's refusal on the page
            _releases(data, current="dev")
            _open(drv, port, "/admin/hub#server", "light", (1440, 900))
            assert _wait(lambda: not _js(drv, "return document.getElementById('unlocked') === null;"))
            drv.find_element("id", "pw").send_keys(pw)
            drv.find_element("id", "btn-unlock").click()
            assert _wait(lambda: _js(drv, "return !document.getElementById('unlocked').hidden;"))
            assert _wait(lambda: _button(drv) == ["Roll back to v8.4.0…", False])
            drv.find_element("id", "btn-rollback").click()
            drv.find_element("id", "rollback-typed").send_keys("v8.4.0")
            drv.find_element("id", "btn-rollback-go").click()
            assert _wait(lambda: "Waiting for its answer" in _text(drv, "rollback-msg")), \
                _text(drv, "rollback-msg")
            assert _button(drv)[1] is True
            req = json.loads((data / "rollback-requested").read_text(encoding="utf-8"))
            assert (req["from"], req["to"]) == ("dev", "v8.4.0")
            _claim(data, "rollback-refused", {"why": "app is paused"})
            assert _wait(lambda: _text(drv, "rollback-msg") ==
                         "The server's updater refused the rollback: app is paused. Nothing changed.",
                         timeout=15), _text(drv, "rollback-msg")
            assert _button(drv) == ["Roll back to v8.4.0…", False]
            assert _errors(drv) == []
        finally:
            drv.quit()
```

- [ ] **Step 2: Run it and watch it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_rollback_smoke.py -q -rs`
Expected: FAIL: `selenium.common.exceptions.JavascriptException: ... Cannot read properties of null (reading 'textContent')` (no `#rollback-msg` yet). If it says SKIPPED, Chrome or chromedriver could not start: fix that first, a skipped smoke proves nothing.

- [ ] **Step 3: The markup.** In `templates/hub_admin.html`, in `<section class="adm-sec" id="server">`, after the Restart caption paragraph (the `<p class="caption">` that begins "Restarting installs a staged update when there is one."), add:

```html
        {#- v9.0 lane V: Roll back (spec D18); the updater on ASAPSV1 does the switch -#}
        <div class="adm-actions" id="rollback-box" data-testid="admin-rollback">
          <button type="button" class="btn" id="btn-rollback" data-testid="rollback-button" disabled>Roll back…</button>
          <span id="rollback-msg" class="msg" role="status"></span>
        </div>
        <div class="restart-confirm" id="rollback-confirm" hidden data-testid="rollback-confirm">
          <p id="rollback-text"></p>
          <ul id="rollback-facts"></ul>
          <p id="rollback-busy-text" hidden></p>
          <ul id="rollback-busy"></ul>
          <label class="field" id="rollback-type"><span id="rollback-type-label">Type the version to confirm</span>
            <input id="rollback-typed" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"
                   data-testid="rollback-typed"></label>
          <div class="adm-actions">
            <button type="button" class="btn btn-danger" id="btn-rollback-go" disabled>Roll back</button>
            <button type="button" class="btn btn-ghost" id="btn-rollback-cancel">Cancel</button>
          </div>
        </div>
        <p class="caption">Roll back puts the previous version back when a new one misbehaves. The updater on
          ASAPSV1 does it and checks the hub starts; the version you leave is held, so it won't install itself
          again.</p>
```

At the end of the `{% block scripts %}`, after `<script src="{{ url_for('static', filename='js/admin_restart.js') }}?v=1"></script>`, add:

```html
<script src="{{ url_for('static', filename='js/rollback.js') }}?v=1"></script>
<script src="{{ url_for('static', filename='js/admin_rollback.js') }}?v=1"></script>
```

In the `{% block head %}` line, change `css/admin.css') }}?v=2` to `css/admin.css') }}?v=3`. In `static/css/admin.css`, after `.restart-confirm ul:empty { display: none; }`, add:

```css
/* v9.0 lane V: Roll back's typed version is a short field, not a full row */
#rollback-type input { max-width: 16rem; }
```

- [ ] **Step 4: The DOM glue.** Create `static/js/admin_rollback.js`:

```javascript
/* admin_rollback.js (v9.0 lane V, spec D18): Roll back in Admin · Server.
   The words and rules come from rollback.js (GCRollback, node-tested). The
   state is GET /api/admin/hub/rollback (a background GET: never activity),
   read on load, every 30 s, and every 2 s while the updater decides. The
   confirmation is inline (like Restart): what happens, each GC running a
   sequence, any work it would cut short, and the target version typed to
   confirm. Roll back posts through GCShell.adminPost (the page's one
   unlock), forcing only past the busy work the confirmation showed. Once the updater takes it, /healthz is watched until another
   process answers, then the page reloads. Text only. */
(function () {
    'use strict';
    const $ = (id) => document.getElementById(id);
    let state = null;
    let opened = null;          // what the open confirmation showed: {target, busy}
    let fast = null;
    let watching = false;

    function msg(text, kind) {
        const m = $('rollback-msg');
        m.textContent = text || '';
        m.className = 'msg' + (kind ? ' ' + kind : '');
    }
    function items(el, list) {
        el.replaceChildren(...list.map((t) => { const li = document.createElement('li'); li.textContent = t; return li; }));
    }
    async function fetchState() {
        try {
            const r = await fetch('/api/admin/hub/rollback', { cache: 'no-store',
                headers: { Accept: 'application/json', 'X-GC-Background': '1' } });
            const res = await window.GCSession.readJson(r);
            return res.status === 200 ? res.body : null;
        } catch (_e) { return null; }
    }
    async function healthz() {
        const ctl = new AbortController();
        const t = setTimeout(() => ctl.abort(), 3000);
        try {
            const r = await fetch('/healthz', { cache: 'no-store', signal: ctl.signal });
            if (!r.ok) return null;
            const b = (await window.GCSession.readJson(r)).body;
            return b && b.status ? b : null;
        } catch (_e) { return null; } finally { clearTimeout(t); }
    }

    function render() {
        const v = window.GCRollback.view(state);
        const b = $('btn-rollback');
        b.textContent = v.label;
        b.disabled = v.disabled;
        if (v.disabled) { $('rollback-confirm').hidden = true; opened = null; }
        msg(v.note, v.kind);
    }

    async function refresh() {
        if (watching) return;
        const s = await fetchState();
        if (watching) return;
        state = s;
        render();
        const o = s && s.outcome;
        if (o && (o.state === 'accepted' || o.state === 'taken')) { stopFast(); watch(); return; }
        if (s && s.pending) startFast(); else stopFast();
    }
    function startFast() { if (!fast) fast = setInterval(refresh, 2000); }
    function stopFast() { if (fast) { clearInterval(fast); fast = null; } }

    function watch() {
        watching = true;
        const oldPid = state && state.pid;
        const oldVersion = state && state.current;
        const target = state && state.outcome && state.outcome.to;
        let tries = 0;
        const timer = setInterval(async () => {
            tries++;
            const b = await healthz();
            if (window.serverReplaced(oldPid, b, oldVersion)) {
                clearInterval(timer);
                const text = window.GCRollback.backText(oldVersion, target, b.version);
                msg(text, text.startsWith('Back up') ? 'ok' : 'err');
                setTimeout(() => location.reload(), 1500);
            } else if (tries > 150) {
                clearInterval(timer);
                msg('The hub did not come back within 5 minutes. Check the tray on ASAPSV1.', 'err');
            }
        }, 2000);
    }

    function open() {
        if (!state || !state.target) return;
        const c = window.GCRollback.confirmText(state);
        const busy = window.GCRollback.busyPrompt(state);
        opened = { target: state.target, busy };
        $('rollback-text').textContent = c.intro;
        items($('rollback-facts'), c.items);
        $('rollback-busy-text').hidden = !busy;
        $('rollback-busy-text').textContent = busy ? busy.text : '';
        items($('rollback-busy'), busy ? busy.items : []);
        const blocked = !!(busy && !busy.canForce);
        $('rollback-type').hidden = blocked;
        $('rollback-type-label').textContent = c.typeLabel;
        $('rollback-typed').value = '';
        const btn = $('btn-rollback-go');
        btn.hidden = blocked;
        btn.textContent = busy ? 'Roll back anyway' : c.goLabel;
        btn.disabled = true;
        $('rollback-confirm').hidden = false;
        (blocked ? $('btn-rollback-cancel') : $('rollback-typed')).focus();
    }
    function typed() {
        $('btn-rollback-go').disabled = !(opened && window.GCRollback.confirmMatches($('rollback-typed').value, opened.target));
    }

    async function go() {
        const btn = $('btn-rollback-go');
        if (btn.disabled) return;
        // force only for the busy work the person was shown; work that started
        // since is refused by the server and named in the message
        const payload = { confirm: $('rollback-typed').value };
        if (opened && opened.busy && opened.busy.canForce) payload.force = true;
        btn.disabled = true;
        const res = await window.GCShell.adminPost('/api/admin/hub/rollback', payload,
            { reason: 'Roll back the hub', quiet: true });
        if (!res) { typed(); return; }                      // the password prompt was cancelled
        if (res.status !== 202) {
            typed();
            msg((res.body && res.body.error) || 'The rollback was refused.', 'err');
            return;
        }
        $('rollback-confirm').hidden = true;
        opened = null;
        await refresh();
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!$('btn-rollback')) return;
        $('btn-rollback').addEventListener('click', open);
        $('rollback-typed').addEventListener('input', typed);
        $('rollback-typed').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
        $('btn-rollback-go').addEventListener('click', go);
        $('btn-rollback-cancel').addEventListener('click', () => {
            $('rollback-confirm').hidden = true;
            opened = null;
            $('btn-rollback').focus();
        });
        refresh();
        setInterval(() => { if (!fast) refresh(); }, 30000);
    });
})();
```

- [ ] **Step 5: Run the smoke and the page's guards and watch them pass.**

Run: `python -m pytest -p no:cacheprovider tests/test_ui_rollback_smoke.py tests/test_ui_shell_admin_smoke.py tests/test_ui_shell_pages.py tests/test_ui_contrast.py tests/test_ui_v31_static.py tests/test_readjson_wiring.py tests/test_release_package.py -q -rs`
Expected: PASS, 0 failed, the two smoke tests not skipped. With `GC_UI_SHOTS=<folder>` set, look at `admin-rollback.png` and `admin-rollback-dark.png`: the confirmation sits under Restart, the typed field is short, the Roll back button is red text.

- [ ] **Step 6: Commit.**

```bash
git add static/js/admin_rollback.js templates/hub_admin.html static/css/admin.css tests/test_ui_rollback_smoke.py
git commit -m "v9 V: Admin · Server > Roll back, with the version typed to confirm" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V11: Diagnostics carry the rollback files (gc-hub)

**Files:**
- Modify: `diagnostics.py`
- Test: `tests/test_diagnostics.py` (append)

- [ ] **Step 1: Write the failing test.** Append to `tests/test_diagnostics.py`:

```python
def test_diagnostics_carry_the_rollback_files(tmp_path):
    """The bundle's updater section has releases.json and any rollback-*
    marker, like staged.json and switch-* (read only, redacted)."""
    (tmp_path / "releases.json").write_text(json.dumps({"current": "v9.0.0", "previous": "v8.4.0",
                                                        "written_at": 1.0, "updater": 2}))
    (tmp_path / "rollback-refused").write_text(json.dumps({"from": "v9.0.0", "to": "v8.4.0",
                                                           "why": "app is paused"}))
    (tmp_path / "rollback-elsewhere.txt").mkdir()          # a folder is never read
    got = diagnostics._updater_files(tmp_path, diagnostics.Secrets([]))
    assert set(got) == {"releases.json", "rollback-refused"}
    assert got["releases.json"]["content"]["previous"] == "v8.4.0"
    assert got["rollback-refused"]["content"]["why"] == "app is paused"
```

- [ ] **Step 2: Run it and watch it fail.**

Run: `python -m pytest -p no:cacheprovider tests/test_diagnostics.py -q -k rollback_files`
Expected: FAIL, `AssertionError: assert set() == {'releases.js...back-refused'}`.

- [ ] **Step 3: Implement.** In `diagnostics.py`:
  - `UPDATER_FILES = ("staged.json", "held-tags.json", "paused", "switching")` becomes `UPDATER_FILES = ("staged.json", "held-tags.json", "paused", "switching", "releases.json")`;
  - in `_updater_files`, `names = list(UPDATER_FILES) + sorted(p.name for p in data_dir.glob("switch-*"))` becomes

    ```python
        names = (list(UPDATER_FILES) + sorted(p.name for p in data_dir.glob("switch-*"))
                 + sorted(p.name for p in data_dir.glob("rollback-*")))
    ```
  - in the module docstring, `` ``switching``, ``switch-*``, ``staged.json``, ``held-tags.json``) are in the data folder and go in the manifest. `` (two lines) becomes:

    ```
      ``switching``, ``switch-*``, ``staged.json``, ``held-tags.json``, and since
      v9 ``releases.json`` and ``rollback-*``) are in the data folder and go in
      the manifest.
    ```

- [ ] **Step 4: Run them and watch them pass.**

Run: `python -m pytest -p no:cacheprovider tests/test_diagnostics.py -q`
Expected: PASS, 0 failed.

- [ ] **Step 5: Commit.**

```bash
git add diagnostics.py tests/test_diagnostics.py
git commit -m "v9 V: diagnostics include releases.json and the rollback files" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task V12: DEPLOY.md and RELEASING.md; the whole suite (gc-hub)

**Files:**
- Modify: `DEPLOY.md`, `RELEASING.md`

- [ ] **Step 1: `DEPLOY.md`.** Insert this section before `## After setup` (after "Restart and background work"):

````markdown
## Roll back from the browser (v9.0.0)

From v9.0.0, Admin · Server has **Roll back to vX.Y.Z**, so a bad release can
be undone without remote desktop. It asks for the admin password and the
version typed to confirm. The updater on ASAPSV1 does the work: it holds the
release you leave (it never installs itself again), switches to the older
one, checks `/healthz`, and switches back by itself if the older one won't
start. Busy work is handled like Restart (a purge refuses it; anything else
asks "Roll back anyway"). A GC running a sequence is not a reason to refuse:
the confirmation names it, and it stops after the run in progress.

**Once, before installing v9.0.0: copy the new updater to ASAPSV1.** The
updater is not deployed by a release tag (it lives outside
`C:\ASAPApps\gc\releases\`).

1. Copy coa-reviewer's `deploy/updater/updater.py` (its `main`, with the
   rollback change merged) to `C:\ASAPApps\updater\updater.py`. Keep the
   old file as `updater.py.bak`.
2. Restart the updater's scheduled task (Task Scheduler: End, then Run) so it
   loads the new file.
3. Check it works: within a minute `C:\ASAPApps\gc\data\releases.json`
   appears, and its `written_at` changes every ~20 s:

   ```
   type C:\ASAPApps\gc\data\releases.json
   ```

   `current` is the running version and `previous` the one Roll back would go
   to (`null` until an older release is installed). `updater.log` shows no
   new errors.

**COA Reviewer is unaffected.** It never asks for a rollback; its Restart and
its updates work as before, and `C:\ASAPApps\coa\data\releases.json` is
one more small file in its data folder.

Until the new updater is in place the button stays greyed out and says "The
server's updater can't roll back from here yet (it needs the v9 copy, see
DEPLOY.md)." The hub never sends a request without a fresh `releases.json`,
and withdraws one nobody answers within a minute (the updater stopped, or
busy installing an update); nothing changes then.

**What it does not do.** It only goes back, one release at a time, to the
newest installed version older than the running one that isn't held. To go
forward again, release a new version, or on ASAPSV1 run
`updater.py switch --app gc --tag vX.Y.Z` (that also lifts the hold). Until
then the older hub's Restart may offer "Restart & install" of the held
version: the updater refuses it and the hub restarts as it is. Rolling back to
a version before v9.0.0 also takes the button away (that version doesn't have
it); the command line still works.
````

- [ ] **Step 2: `RELEASING.md`.** In §5, replace

````markdown
**Rolling back** (immediate, one command):

```
python C:\ASAPApps\updater\updater.py rollback --app gc
```
````

with

````markdown
**Rolling back** (immediate): from v9.0.0, Admin · Server > **Roll back to
vX.Y.Z** (the admin password, then the version typed to confirm; see
DEPLOY.md, "Roll back from the browser"; it needs the updater copied to
ASAPSV1 once). On ASAPSV1 the command still works:

```
python C:\ASAPApps\updater\updater.py rollback --app gc
```

The button goes to the newest installed release *older* than the running one
that isn't held; the command goes to the most recently installed other
release (after a re-stage that can be a newer one). Both hold the release
they leave, so it never installs itself again.
````

and in §7's table replace the row

```markdown
| Deployed and broken | `updater.py rollback --app gc`, then read `C:\ASAPApps\gc\data\app.log` |
```

with

```markdown
| Deployed and broken | Admin · Server > **Roll back** (or `updater.py rollback --app gc`), then read `C:\ASAPApps\gc\data\app.log` |
```

- [ ] **Step 3: Run everything.**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/ -q -rs` then `node tests/js/run.js`
Expected: PASS, 0 failed (the Selenium tests not skipped), every node line `PASS`.

- [ ] **Step 4: Commit.**

```bash
git add DEPLOY.md RELEASING.md
git commit -m "v9 V: DEPLOY/RELEASING: Roll back from the browser; copy the updater before v9.0.0" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 5: Critic, then merge** into `feat/chemstation-bridge` (master §0), after V5's coa-reviewer branch is merged (DEPLOY.md points at it).

---

## Lane V done when

coa-reviewer, in `~/Projects/coa-reviewer-rollback` (then on `main` after the merge):

```bash
set -o pipefail
~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider tests/test_updater.py tests/test_updater_flags_documented.py tests/test_restart_update.py tests/test_restart_switch.py
~/Projects/coa-reviewer/.venv/bin/python -m pytest -p no:cacheprovider
grep -n "honour_rollback_request(a)\|write_releases(a)" deploy/updater/updater.py   # both in the while True loop
git -C ~/Projects/coa-reviewer status --short     # the shared checkout: still only its own changelog edits
```

gc-hub, in the lane worktree (then on `feat/chemstation-bridge` after the merge):

```bash
set -o pipefail
python -m pytest -p no:cacheprovider tests/test_rollback_request.py tests/test_rollback_api.py tests/test_rollback_boot.py tests/test_ui_rollback_smoke.py tests/test_route_fates.py tests/test_diagnostics.py tests/test_restart_update.py tests/test_restart_guard.py -q -rs
python -m pytest -p no:cacheprovider tests/ -q
node tests/js/run.js
git diff feat/chemstation-bridge --stat -- restart_update.py supervisor.py   # empty: the shared copies are untouched
```

All exit 0, nothing skipped among the rollback tests. The rollout (lane R): the new `updater.py` is copied to `C:\ASAPApps\updater\` and `C:\ASAPApps\gc\data\releases.json` is seen updating **before** v9.0.0 is installed (DEPLOY.md, "Roll back from the browser").

**For lane R's `CLAUDE.md` (suggested, one bullet under Deployment):** "**Roll back from the browser** (v9.0.0, spec D18): Admin · Server > Roll back (`rollback_api.py`, `GET/POST /api/admin/hub/rollback`; admin password, the target version typed to confirm; busy/blocked like Restart; a request holds the process's restart claim). The updater (coa-reviewer `updater.py`, copied by hand) writes `<data>/releases.json` every tick (`current`, `previous` = newest installed older release not held, `written_at`) and claims `rollback-requested` by renaming it to `rollback-accepted`/`rollback-refused`; `rollback_request.py` is the hub's half (not in `restart_update.py`, which must stay identical to coa-reviewer's). An unclaimed request is withdrawn after 60 s; start-up clears the rollback files."

## Critic brief

Give a blind reviewer both diffs (coa-reviewer `updater/rollback-request`, gc-hub lane V), master §9b, spec D18/§20, and this list. Ask for evidence (a test name or a line) for each:

1. **Replay and double rollback.** Can a stale or replayed `rollback-requested` roll back twice, or roll *forward*? (`from` must equal `current_version()`, `to` must equal `rollback_target(...)` computed now, `at` within 45 s; `test_a_replayed_request_never_rolls_back_twice`, the `v9.0.1` refusal case.) Can two POSTs race into two requests? (`_lock`, `O_EXCL`, `_state["active"]`, the restart claim.)
2. **Held releases.** Can any path roll back *into* a held release: through `rollback_target`, a hand-written request naming it, a case or `v` difference (`V8.4.0` vs `v8.4.0`), a folder named `8.4.0`? Does a reverted rollback leave the running release held (note 9), and does that change a later target?
3. **Markers that outlive their moment.** Can a refused, withdrawn or unclaimed request leave a `rollback-requested` that a later updater tick, a restarted updater, a newly copied updater or a later hub start honours? (Refusals are renamed, never left; the watcher withdraws at 60 s; the updater refuses anything over 45 s; `_tidy_switch_files` clears all three at start-up; the tray's Stop exits mid-wait: what happens then, with `paused` written?) Can an old outcome file be read as a new request's answer (`write_rollback_request` removes them; `read_rollback_outcome(at=)` matches)?
4. **Old updater, new file.** With the pre-v9 `updater.py` still on ASAPSV1: no `releases.json` is written, the button is disabled with the reason, the POST is 409 before writing anything. If a `releases.json` is left from a newer updater that was put back to the old one, the 120 s staleness covers it; if a request is written in that window, nobody claims it and the hub withdraws it at 60 s. Check nothing in COA Reviewer reads or trips over `releases.json` or `rollback-*` (its `_tidy_after_last_run`, packaging, tests).
5. **Claim before act.** Is `rollback-accepted` written and the current release held *before* `switch()` runs, and does a claim that fails (the hub withdrew it in between, a Windows sharing violation) act on nothing and not loop (`_CLAIM_FAILURES`)?
6. **The process during and after.** While pending, can an admin job start, a second Restart run, or the 3 AM restart fire? After acceptance, are the hub's threads stopped before the kill, and does a process the updater failed to kill exit by itself (`ACCEPTED_WAIT_SECONDS`) instead of serving with its threads stopped? After refused/unanswered, is the restart claim given back exactly once?
7. **Busy and blocked.** Same answers as `/api/restart` for every `busy_reasons`/`blocking_reasons` item; a purge can never be forced.
8. **The target the updater picks vs the one the page shows.** `releases.json` can be up to 20 s old: if a stage or another switch moves `previous` in between, does the updater refuse (it does: `to` != target) and does the page say so?
9. **A target that never ran.** The updater keeps no record of which releases passed a health check; an older release folder whose staging failed can be the target. Confirm `switch()` health-checks it, switches back, holds it, and that `last_rollback` (ok false) reaches the page after it reloads.
10. **Words and safety on the page.** Every string from the server or `releases.json` (`why`, tags, instrument names) goes through `textContent`; the typed-version rule is the same in Python and JS; the Selenium smoke ran (not skipped) in both themes at both sizes.

## Self-review against §9b and D18

- §9b updater: `releases.json` every tick, atomically, with `current`, `previous` (= `rollback_target`), `installed` (newest first), `held`, `written_at`, `"updater": 2` — V2/V4 (plus `last_rollback`, note 7). `rollback-requested` honoured after `honour_switch_request`, refused unless fresh, not paused, no switch under way, `from` = running, `to` = target; claimed by rename to accepted/refused with `why`; accepted → `hold_tag(current)` then `switch(app, to, force=True)` — V3, V4. COA Reviewer unaffected — note 14, V5's docs, the full coa-reviewer suite.
- §9b hub: every listed name exists with its signature (in `rollback_request.py`, note 1); `RELEASES_MAX_AGE_SECONDS = 120`; the three reasons in plain words, the no-file one verbatim; `write_rollback_request` False while one is pending; start-up clears the rollback files — V6, V8.
- §9b routes: session GET with `current, target, reason, busy, sequences, pending, outcome` (+ note 6); POST `{password, confirm}` with the typed tag case-insensitive with or without `v` (`v8.4.0`, `8.4.0`, `V8.4.0` tested) → 202 `{state: "requested", target}`; 409 not available, busy (Restart's reasons), pending — V7, V8. The page polls the GET: accepted → "Rolling back: the hub restarts as v8.4.0 within a minute"; refused → the updater's reason; unclaimed after `PICKUP_SECONDS` → withdrawn and "didn't answer" — V7, V9, V10. An active sequence does not block, the confirmation names the GC and says it stops after the run in progress — V7 (`test_an_active_sequence_does_not_block`), V9, V10.
- D18: admin password and the version typed (V7, V10); the updater switches to the newest installed release older than the running one and holds the abandoned one (V1, V3); no remote desktop (V10); agents follow the hub (nothing to do in this lane). §20: the updater copy before v9.0.0, and an old updater → "not picked up, nothing changes" (V12 DEPLOY.md; V6/V7 `NO_UPDATER`, `unanswered`).
