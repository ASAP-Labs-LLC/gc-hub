"""labvision_choice.py (v10.2): which LabVision tests a GC's "From LabVision"
list asks for.

Ryan: "please have an option to select which tests it grabs from LabVision
... that saves the config until it's changed later." The builder is per GC
(GC-1 and GC-2 may run different tests), so the choice is too.

* **Where:** ``settings_kv["labvision_tests:<iid>"]``, JSON ``{"tests": [...],
  "by": <actor>, "at": <utc iso>}``. No schema step: v10.1.0 never reads the
  key, so a rollback simply asks for D2887 again and coming back to v10.2
  finds the choice (DEPLOY.md, "LabVision picker").
* **Until someone saves one** a GC asks for ``labvision.D2887_TESTS`` (today's
  list, ``("D2887",)``); a damaged row reads as that default too.
* **Who:** any signed-in person (it narrows a read-only list: no admin
  password), behind the cross-site write guard (``app``'s ``before_request``).
  Each change is one transaction: the row and an ``instrument_events`` row
  (``labvision_tests``, ``detail: {tests, before}``, ``by`` =
  ``web_auth.actor()``); then an app.log line "LabVision tests for GC-2:
  D2887, D2887 Ext. (by Ryan C (10.0.0.5))" and a live ``instrument`` event.
  Saving what is already in force changes nothing (no event, no line).
* **What a choice may be** (``clean``; mirrored by
  ``static/js/labvision_tests_logic.js``): a list of 1 to ``MAX_TESTS`` names,
  each 1 to ``MAX_NAME`` printable characters once trimmed (``str.isprintable``:
  no line breaks, tabs inside a name or other invisible characters). A name
  repeated in another letter case is dropped, as LabVision's own
  ``parse_multi`` drops it from ``?test=`` (LabCore.py), and the list is kept
  A to Z (letter case ignored) so the same choice is always the same query.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import labvision
import live
import store
from cs_status import BadRequest

log = logging.getLogger("labvision")

KEY = "labvision_tests:{iid}"
EVENT = "labvision_tests"
MAX_TESTS = 20
MAX_NAME = 80
ERR_NOT_A_LIST = "tests must be a list of test names"
ERR_NONE = "Choose at least one test."
ERR_TOO_MANY = f"Choose {MAX_TESTS} tests at most."
ERR_NAME = f"A test's name is 1 to {MAX_NAME} printable characters."


def valid_name(name: Any) -> bool:
    """A test's name as the hub keeps it: already trimmed, 1 to ``MAX_NAME``
    printable characters."""
    return (isinstance(name, str) and 0 < len(name) <= MAX_NAME and name == name.strip()
            and name.isprintable())


def clean(raw: Any) -> list:
    """The names to keep, A to Z; ``BadRequest`` (plain words) otherwise."""
    if not isinstance(raw, list):
        raise BadRequest(ERR_NOT_A_LIST)
    out: list = []
    seen: set = set()
    for item in raw:
        if not isinstance(item, str):
            raise BadRequest(ERR_NAME)
        name = item.strip()
        if not name:
            continue
        if not valid_name(name):
            raise BadRequest(ERR_NAME)
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    if not out:
        raise BadRequest(ERR_NONE)
    if len(out) > MAX_TESTS:
        raise BadRequest(ERR_TOO_MANY)
    return sorted(out, key=lambda n: (n.casefold(), n))


def _read(raw: Optional[str]) -> Optional[dict]:
    """The stored choice, checked; None when there is none or it is damaged."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("tests"), list):
        return None
    try:
        tests = clean(value["tests"])
    except BadRequest:
        return None
    if tests != value["tests"]:          # stored by this module: already clean
        return None
    by, at = value.get("by"), value.get("at")
    return {"tests": tests, "by": by if isinstance(by, str) else None,
            "at": at if isinstance(at, str) else None}


def _view(iid: str, row: Optional[dict]) -> dict:
    default = list(labvision.D2887_TESTS)
    if row is None:
        return {"instrument_id": iid, "tests": default, "default": default, "saved": False,
                "by": None, "at": None}
    return {"instrument_id": iid, "tests": list(row["tests"]), "default": default, "saved": True,
            "by": row["by"], "at": row["at"]}


def chosen(iid: str, *, db: store.Db = None) -> dict:
    """``{instrument_id, tests, default, saved, by, at}``: the tests the GC's
    list asks for (the default until someone saves a choice)."""
    return _view(iid, _read(store.settings_kv.get(KEY.format(iid=iid), db=db)))


def tests_for(iid: str, *, db: store.Db = None) -> tuple:
    """The names ``labvision.samples_for_date`` asks for, for this GC."""
    return tuple(chosen(iid, db=db)["tests"])


def save(iid: str, tests: Any, *, by: str, name: Optional[str] = None,
         db: store.Db = None) -> dict:
    """Keep ``tests`` for the GC ``iid`` (``name``: its display name, for the
    log line). ``chosen(...)`` plus ``changed``."""
    new = clean(tests)
    key = KEY.format(iid=iid)
    changed = False
    before: list = []
    with store.connection(db) as conn:
        with store.write_txn(conn):
            current = _view(iid, _read(store.settings_kv.get(key, db=conn)))
            before = current["tests"]
            if new != before:
                changed = True
                store.settings_kv.set(key, json.dumps(
                    {"tests": new, "by": by, "at": store.now_iso()}), db=conn)
                store.instrument_events.add(conn, iid, EVENT, by=by,
                                            detail={"tests": new, "before": before})
    if changed:
        log.info("LabVision tests for %s: %s (by %s)", name or iid, ", ".join(new), by)
        live.publish("instrument", {"instrument_id": iid})
    return dict(chosen(iid, db=db), changed=changed)
