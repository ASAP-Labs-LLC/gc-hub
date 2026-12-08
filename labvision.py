"""labvision.py: a day's D2887 samples from LabVision for the sequence
builder's "From LabVision" list (v9; spec §7, §15). Read-only, server-side:
``GET <labvision_url>/api/samples?start=D&end=D&test=<each D2887 test>``
through ``lem_machines.fetch_json`` (no proxy, no redirects, 8 s hard
deadline, 1 MB, ``User-Agent: gc-hub/<version>``), 60 s cache per day, the
last answer kept when LabVision fails. ``LABVISION_URL`` (environment) wins
over the ``labvision_url`` setting (admin, not this machine); tests point it
at a stub. Only Lab IDs and test names are passed on (no customers).

**v9.6: the person's own sign-in.** From the internet LabVision answers
``/api/samples`` only with a signed-in LabLink session (LabCore's
``remote_access``: 401 ``{"error": "Sign in to LabVision to continue.",
"signin": true}`` otherwise). Every fetch carries the asking person's
``labvision_session.Credential`` as ``Authorization: Bearer <token>``, and
only to the origin that minted it (an admin-set ``labvision_url`` elsewhere
never receives it: ``elsewhere``). With no credential LabVision is not asked
at all; the answer has ``sign_in: {reason, can_sign_in}`` (``none``,
``admin`` for the break-glass session, ``expired`` when LabVision refused it:
401, or a 403 whose JSON says ``signin: true``; any other 403 is "couldn't
reach" and keeps the token) and
its plain words in ``error``, and the page offers an inline sign-in. A
refused credential is dropped (``on_rejected``) and holds nobody else back
(only a network failure pauses asking for 30 s). The list is not per-person
data, so a fresh cached day serves anyone signed in to the hub; only an
authenticated answer ever fills the cache."""
from __future__ import annotations

import json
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
import labcore_auth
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
CACHE_DAYS = 14                   # at most this many dates kept (the newest asked)
RETRY_AFTER_FAILURE_SECONDS = 30  # like lem_machines: a failed LabVision is left alone this long
MAX_SAMPLES = 1000
ERR_UNREACHABLE = "LabVision could not be reached."
ERR_UNREADABLE = "LabVision's answer could not be read."
ERR_SIGN_IN = "LabVision asked for a sign-in, so the hub can't list its samples yet."
# v9.6: why the list needs a sign-in, in plain words (the page shows them as they are)
SIGN_IN_WORDS = {
    "none": "Sign in to LabVision to see its samples. The hub asks again after it restarts.",
    "admin": "You signed in with the admin password. Sign in to LabVision to see its samples.",
    "expired": "Your LabVision sign-in has ended. Sign in again to see its samples.",
    "elsewhere": ("The LabVision address in Settings isn't where people sign in, so the hub "
                  "can't use your sign-in there. Ask an admin to check it."),
}
_LAB_KEYS = ("lab_id", "labId", "sample_id", "sampleId", "id")

_lock = threading.Lock()
_cache: dict = {}          # (url, day) -> (monotonic, samples)
_failed: dict = {}         # url -> (monotonic, error sentence) of the last failed fetch
_clock: Callable[[], float] = time.monotonic


def reset_cache() -> None:
    """Tests only."""
    with _lock:
        _cache.clear()
        _failed.clear()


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
        if not isinstance(it, dict):
            continue
        lab = next((it[k] for k in _LAB_KEYS
                    if isinstance(it.get(k), (str, int)) and not isinstance(it.get(k), bool)), None)
        lab = str(lab).strip() if lab is not None else ""
        if not cs_rules.valid_sample_name(lab):
            continue
        if len(out) >= MAX_SAMPLES and lab.casefold() not in seen:
            continue
        tests = []
        raw_tests = it.get("tests") if isinstance(it.get("tests"), list) else []
        if isinstance(it.get("test"), str):          # LabCore's rows: one per sample and test
            raw_tests = raw_tests + [it["test"]]
        for t in raw_tests:
            name = t if isinstance(t, str) else (
                (t.get("name") or t.get("test") or t.get("test_name")) if isinstance(t, dict) else None)
            if isinstance(name, str) and name.strip():
                tests.append(name.strip()[:200])
        key = lab.casefold()
        if key in seen:                              # the same sample again: its other tests
            row = next(o for o in out if o["lab_id"].casefold() == key)
            row["tests"] = (row["tests"] + [t for t in tests if t not in row["tests"]])[:20]
            continue
        seen.add(key)
        out.append({"lab_id": lab, "tests": tests[:20]})
    return out


def _fetch(url: str, headers: Optional[Mapping] = None) -> Any:
    return lem_machines.fetch_json(url, timeout=TIMEOUT_SECONDS, headers=headers)


def _signed_in_refusal(exc: urllib.error.HTTPError) -> bool:
    """LabVision ended the sign-in: a 401, or a JSON body saying ``signin: true``
    (LabCore's own words). Any other 403 (Cloudflare, a proxy) is "couldn't
    reach": the person's token is kept."""
    if exc.code == 401:
        return True
    if exc.code != 403:
        return False
    # the body was read inside the fetch's deadline (lem_machines: ``body_peek``); never here
    raw = getattr(exc, "body_peek", None)
    if not isinstance(raw, bytes) or not raw:
        return False
    try:
        body = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001 - not JSON: not about the sign-in
        return False
    return isinstance(body, dict) and body.get("signin") is True


def _sign_in(reason: str, hit, db) -> dict:
    out = {"samples": _annotate(hit[1], db) if hit is not None else [],
           "source": "cached" if hit is not None else "unavailable",
           "error": SIGN_IN_WORDS[reason],
           "sign_in": {"reason": reason, "can_sign_in": reason != "elsewhere"}}
    return out


def _annotate(samples: list, db) -> list:
    """Each sample with ``already_run``: "Ran on GC-1 2026-11-30" when the hub
    has a final run of that Lab ID (any instrument), else None."""
    import sequences
    with store.connection(db) as conn:
        ran = sequences.already_run(conn, [s["lab_id"] for s in samples])
    return [dict(s, already_run=ran.get(s["lab_id"])) for s in samples]


def samples_for_date(day: date, *, db=None, now=None, fetch: Optional[Callable] = None,
                     credential=None, missing: str = "none",
                     on_rejected: Optional[Callable[[], Any]] = None) -> dict:
    """``{"samples": [...], "source": live|cached|unavailable, "error"?,
    "sign_in"?: {reason, can_sign_in}}``. ``credential``: the asking person's
    ``labvision_session.Credential`` (None: ``missing`` says why: ``none`` or
    ``admin``); ``on_rejected`` is called when LabVision refuses it."""
    if not isinstance(day, date):
        raise BadRequest("date must be YYYY-MM-DD")
    if missing not in ("none", "admin"):
        missing = "none"
    import settings
    db = _db(db)
    base = resolve_url(settings.load_settings())
    key = (base, day.isoformat())
    with _lock:
        hit = _cache.get(key)
    if hit is not None and _clock() - hit[0] <= CACHE_SECONDS:
        return {"samples": _annotate(hit[1], db), "source": "live"}
    if credential is None:
        return _sign_in(missing, hit, db)
    if labcore_auth.origin_of(base) != getattr(credential, "origin", None):
        return _sign_in("elsewhere", hit, db)
    with _lock:
        failed = _failed.get(base)
    if failed is not None and _clock() - failed[0] < RETRY_AFTER_FAILURE_SECONDS:
        if hit is not None:
            return {"samples": _annotate(hit[1], db), "source": "cached", "error": failed[1]}
        return {"samples": [], "source": "unavailable", "error": failed[1]}
    query = urllib.parse.urlencode([("start", day.isoformat()), ("end", day.isoformat())]
                                   + [("test", t) for t in D2887_TESTS])
    error = None
    try:
        samples = normalise((fetch or _fetch)(f"{base}{PATH}?{query}",
                                              {"Authorization": "Bearer " + credential.token}))
    except urllib.error.HTTPError as exc:
        if _signed_in_refusal(exc):
            log.info("LabVision refused the sign-in of %s; asking for a new one", credential.name)
            if on_rejected is not None:
                try:
                    on_rejected()
                except Exception:  # noqa: BLE001
                    log.exception("could not drop a refused LabVision sign-in")
            return _sign_in("expired", hit, db)
        error = ERR_UNREACHABLE
    except lem_machines.Unreadable:
        error = ERR_UNREADABLE
    except Exception as exc:  # noqa: BLE001 - network, deadline
        log.warning("LabVision samples for %s failed: %s", day, type(exc).__name__)
        error = ERR_UNREACHABLE
    if error is None:
        with _lock:
            _failed.pop(base, None)
            _cache[key] = (_clock(), samples)
            while len(_cache) > CACHE_DAYS:              # drop the date asked longest ago
                del _cache[min(_cache, key=lambda k: _cache[k][0])]
        return {"samples": _annotate(samples, db), "source": "live"}
    with _lock:
        _failed[base] = (_clock(), error)
    if hit is not None:
        return {"samples": _annotate(hit[1], db), "source": "cached", "error": error}
    return {"samples": [], "source": "unavailable", "error": error}
