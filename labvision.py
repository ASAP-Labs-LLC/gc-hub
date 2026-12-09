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
authenticated answer ever fills the cache.

**v10.2: which tests.** ``samples_for_date(tests=)`` asks for the GC's chosen
tests (``labvision_choice``; ``D2887_TESTS`` until someone saves a choice),
one ``test=`` each, in the order given; each (day, tests) has its own cache
entry, so one GC's list never answers another's. LabVision matches ``test=``
exactly (LabCore.py ``query_database``: ``t.test_name IN (?, ...)``, after
``parse_multi`` trims each and drops a repeat in another letter case).
``list_tests()`` is LabVision's own list of tests for the picker: ``GET
/api/test-names`` (LabCore.py ``_serve_test_names``: ``{"tests": [SELECT
DISTINCT test_name FROM sample_tests ORDER BY test_name]}``, every test it has
ever recorded; not in ``remote_access.PUBLIC_PATHS``, so from the internet it
needs the same sign-in as ``/api/samples``), with the same credential rules,
refusals and 30 s pause, cached for ``NAMES_CACHE_SECONDS``; only names the
hub could keep (``valid_test_name``) are passed on, A to Z."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
from datetime import date
from typing import Any, Callable, Iterable, Mapping, Optional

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
NAMES_PATH = "/api/test-names"    # v10.2: every test LabVision has recorded
VIEWER_CONFIG_PATH = "/api/viewer-config"  # v10.5.1: column_rules/merges alias groups
CATALOG_PATH = "/api/catalog"              # v10.5.1: catalog legacy_names aliases
RERUNS_PATH = "/api/reruns"                # v10.5.1: pending add-on / rerun tests
D2887_TESTS = ("D2887",)          # spec §21 q6; v10.2: the default until a GC's tests are chosen
TEST_NAME_MAX = 80                # v10.2: a test's name the hub keeps (labvision_choice)
TIMEOUT_SECONDS = 8
LABVISION_MAX_BYTES = 8 * 1024 * 1024      # v10.5.1: multi-day + matrix JSON headroom (gzipped on wire)
MAX_RANGE_DAYS = 31               # v10.5.1: largest start..end span for /api/labvision/samples
MAX_EXPANDED_TESTS = 80           # v10.5.1: upper cap on chosen + alias test names per query
CACHE_SECONDS = 60
NAMES_CACHE_SECONDS = 300
CACHE_DAYS = 14                   # at most this many (date, tests) lists kept (the newest asked)
MAX_NAMES = 2000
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
# v10.2: the same, for LabVision's list of tests (the picker)
NAMES_SIGN_IN_WORDS = {
    "none": "Sign in to LabVision to list all of its tests.",
    "admin": "You signed in with the admin password. Sign in to LabVision to list all of its tests.",
    "expired": "Your LabVision sign-in has ended. Sign in again to list all of its tests.",
    "elsewhere": SIGN_IN_WORDS["elsewhere"],
}
_LAB_KEYS = ("lab_id", "labId", "sample_id", "sampleId", "id")

_lock = threading.Lock()
_cache: dict = {}          # (url, day, tests) or (url, start, end, tests, expand, reruns) -> (monotonic, samples, expanded)
_names: dict = {}          # url -> (monotonic, test names)
_viewer_config: dict = {}  # url -> (monotonic, dict|None)
_catalog: dict = {}        # url -> (monotonic, dict|None)
_reruns_probe: dict = {}   # url -> (monotonic, bool)  False after 404/405
_failed: dict = {}         # url -> (monotonic, error sentence) of the last failed fetch
_EXPIRED = object()        # _ask: LabVision ended the sign-in
_clock: Callable[[], float] = time.monotonic


def reset_cache() -> None:
    """Tests only."""
    with _lock:
        _cache.clear()
        _names.clear()
        _viewer_config.clear()
        _catalog.clear()
        _reruns_probe.clear()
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


def valid_test_name(name: Any) -> bool:
    """A test's name the hub can keep: trimmed, 1 to ``TEST_NAME_MAX``
    printable characters (``str.isprintable``: no line breaks or other
    invisible characters)."""
    return (isinstance(name, str) and 0 < len(name) <= TEST_NAME_MAX and name == name.strip()
            and name.isprintable())


def normalise_names(payload: Any) -> list:
    """LabVision's ``{"tests": [...]}`` (or a bare list) -> the names the
    hub could keep, each once, A to Z (letter case ignored, then as spelt)."""
    items = payload if isinstance(payload, list) else (
        payload.get("tests") if isinstance(payload, dict) else None)
    if not isinstance(items, list):
        raise lem_machines.Unreadable("no test list")
    out, seen = [], set()
    for t in items:
        name = t.strip() if isinstance(t, str) else None
        if not valid_test_name(name) or name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= MAX_NAMES:
            break
    return sorted(out, key=lambda n: (n.casefold(), n))


_NUM_SPLIT_RE = re.compile(r"(\d+)")
_ASTM_PREFIX_RE = re.compile(
    r"^ASTM\s+[A-Za-z0-9/.\-]+(?:\s+Method\s+[A-Za-z0-9]+)?\s*-\s*(.+)$",
    re.IGNORECASE,
)


def _lab_id_sort_key(lab_id: str) -> tuple:
    """Natural ascending sort key (low to high): numeric runs compare as ints
    so 999 < 1000 and 26-99 < 26-100; text runs compare case-insensitively
    with exact spelling as a deterministic tiebreak."""
    parts = _NUM_SPLIT_RE.split(lab_id)
    return (tuple((0, int(p)) if p.isdigit() else (1, p.casefold()) for p in parts if p), lab_id)


def _clean_alias_name(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    if not name or not name.isprintable() or len(name) > 200:
        return None
    return name


def build_alias_map(viewer_config: Optional[Mapping] = None,
                    catalog_data: Optional[Mapping] = None) -> tuple[dict[str, set[str]], set[str]]:
    """Build LabVision test-name equivalence groups and known test names from
    ``/api/viewer-config`` (``column_rules.groups``, ``column_merges``,
    ``column_merges_quick``) and ``/api/catalog`` (``legacy_names`` grouped by
    ``column_id``).

    Returns ``(alias_map, known_names)`` where ``alias_map[name.casefold()]``
    is the set of all equivalent test names in the same connected component,
    and ``known_names`` is the set of all valid test names referenced in the
    config/catalog (used for ASTM-prefix counterpart matching without an extra
    ``/api/test-names`` round-trip)."""
    adj: dict[str, set[str]] = {}
    canonical: dict[str, str] = {}
    known: set[str] = set()

    def _register(raw: Any) -> Optional[str]:
        name = _clean_alias_name(raw)
        if not name:
            return None
        key = name.casefold()
        canonical.setdefault(key, name)
        known.add(name)
        return key

    def _link_group(raw_names: Iterable[Any]) -> None:
        keys = [k for k in (_register(r) for r in raw_names) if k is not None]
        if len(keys) < 2:
            return
        head = keys[0]
        adj.setdefault(head, set())
        for k in keys[1:]:
            adj.setdefault(k, set()).add(head)
            adj[head].add(k)

    if isinstance(viewer_config, Mapping):
        rules = viewer_config.get("column_rules")
        if isinstance(rules, Mapping):
            groups = rules.get("groups")
            if isinstance(groups, list):
                for grp in groups:
                    if isinstance(grp, Mapping) and isinstance(grp.get("methods"), list):
                        _link_group(grp["methods"])
            for list_key in ("order", "hidden"):
                vals = rules.get(list_key)
                if isinstance(vals, list):
                    for v in vals:
                        _register(v)
        for merge_key in ("column_merges", "column_merges_quick"):
            merges = viewer_config.get(merge_key)
            if isinstance(merges, Mapping):
                for target, sources in merges.items():
                    if isinstance(sources, list):
                        _link_group([target] + sources)
        for map_key in ("column_nicknames", "column_widths"):
            mp = viewer_config.get(map_key)
            if isinstance(mp, Mapping):
                for k in mp:
                    if isinstance(k, str) and not k.startswith("detailed::"):
                        _register(k)
        order = viewer_config.get("column_order")
        if isinstance(order, list):
            for v in order:
                _register(v)

    if isinstance(catalog_data, Mapping):
        legacy = catalog_data.get("legacy_names")
        if isinstance(legacy, list):
            by_col: dict[Any, list[str]] = {}
            for row in legacy:
                if not isinstance(row, Mapping):
                    continue
                alias = _clean_alias_name(row.get("alias"))
                if not alias:
                    continue
                _register(alias)
                cid = row.get("column_id")
                if cid is not None:
                    by_col.setdefault(cid, []).append(alias)
            for names in by_col.values():
                _link_group(names)

    # Connected components so chained merges resolve transitively
    alias_map: dict[str, set[str]] = {}
    visited: set[str] = set()
    for start_key in adj:
        if start_key in visited:
            continue
        comp_keys: set[str] = set()
        stack = [start_key]
        while stack:
            cur = stack.pop()
            if cur in comp_keys:
                continue
            comp_keys.add(cur)
            stack.extend(adj.get(cur, ()) - comp_keys)
        visited.update(comp_keys)
        comp_names = {canonical[k] for k in comp_keys}
        for k in comp_keys:
            alias_map[k] = comp_names
    return alias_map, known


def expand_test_aliases(chosen: Iterable[str],
                        alias_map: Optional[Mapping[str, Iterable[str]]] = None,
                        available_names: Optional[Iterable[str]] = None) -> tuple[str, ...]:
    """Expand a GC's chosen tests with LabVision's own merged alias names and
    exact ASTM-prefix counterparts known to LabVision. Chosen tests always come
    first in their original order; case-fold repeats are dropped; capped at
    ``MAX_EXPANDED_TESTS``."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        if len(out) >= MAX_EXPANDED_TESTS:
            return
        k = name.casefold()
        if k in seen:
            return
        seen.add(k)
        out.append(name)

    chosen_list = [t for t in chosen if isinstance(t, str) and t.strip()]
    for t in chosen_list:
        _add(t)

    # 1. Exact equivalence groups from LabVision's viewer-config / catalog
    extras: list[str] = []
    if alias_map:
        for t in chosen_list:
            for alt in alias_map.get(t.casefold(), ()):
                if isinstance(alt, str) and alt.casefold() not in seen:
                    extras.append(alt)

    # 2. Exact ASTM-prefix counterpart match against known LabVision names
    #    (e.g., "ASTM D2887/D86 - Distillation in Petroleum Products, 20% Recovery"
    #     <-> "Distillation in Petroleum Products, 20% Recovery")
    if available_names:
        avail_by_key: dict[str, str] = {}
        avail_by_base: dict[str, list[str]] = {}
        for raw in available_names:
            name = _clean_alias_name(raw)
            if not name:
                continue
            avail_by_key.setdefault(name.casefold(), name)
            m = _ASTM_PREFIX_RE.match(name)
            if m:
                base = m.group(1).strip().casefold()
                avail_by_base.setdefault(base, []).append(name)
        for t in list(chosen_list) + extras:
            m = _ASTM_PREFIX_RE.match(t)
            if m:
                base = m.group(1).strip().casefold()
                plain = avail_by_key.get(base)
                if plain:
                    extras.append(plain)
            else:
                for prefixed in avail_by_base.get(t.casefold(), ()):
                    extras.append(prefixed)

    for alt in sorted(set(extras), key=lambda n: (n.casefold(), n)):
        _add(alt)
    return tuple(out)


def normalise(payload: Any) -> list:
    """``[{lab_id, tests, ...}]`` from LabVision's answer (a list, or ``samples`` /
    ``data``), sorted low to high by Lab ID; a Lab ID ChemStation would refuse,
    or a repeat, is left out. Never passes on customer names."""
    items = payload if isinstance(payload, list) else (
        payload.get("samples", payload.get("data")) if isinstance(payload, dict) else None)
    if not isinstance(items, list):
        raise lem_machines.Unreadable("no sample list")
    out: list[dict] = []
    by_key: dict[str, dict] = {}
    status_flags: dict[str, list[bool]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        lab = next((it[k] for k in _LAB_KEYS
                    if isinstance(it.get(k), (str, int)) and not isinstance(it.get(k), bool)), None)
        lab = str(lab).strip() if lab is not None else ""
        if not cs_rules.valid_sample_name(lab):
            continue
        key = lab.casefold()
        if len(out) >= MAX_SAMPLES and key not in by_key:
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
        logged = next((it[k].strip()[:32] for k in ("received_at", "logged_at")
                       if isinstance(it.get(k), str) and it.get(k).strip()), None)
        raw_status = it.get("status")
        raw_result = it.get("result")
        is_resulted: Optional[bool] = None
        if isinstance(raw_status, str) and raw_status.strip().lower() in ("pending", "resulted"):
            is_resulted = raw_status.strip().lower() == "resulted"
        elif isinstance(raw_result, str):
            is_resulted = bool(raw_result.strip())
        if key in by_key:                            # the same sample again: its other tests
            row = by_key[key]
            row["tests"] = (row["tests"] + [t for t in tests if t not in row["tests"]])[:40]
            if logged and (not row.get("logged_at") or logged > row["logged_at"]):
                row["logged_at"] = logged
        else:
            row = {"lab_id": lab, "tests": tests[:40]}
            if logged:
                row["logged_at"] = logged
            by_key[key] = row
            out.append(row)
        if is_resulted is not None:
            status_flags.setdefault(key, []).append(is_resulted)
    for key, flags in status_flags.items():
        if flags and all(flags):
            by_key[key]["resulted"] = True
    out.sort(key=lambda row: _lab_id_sort_key(row["lab_id"]))
    return out


def normalise_reruns(payload: Any, query_tests: Iterable[str]) -> list:
    """Parse LabCore's ``GET /api/reruns?start=S&end=E&pending=1`` into
    ``[{lab_id, tests, rerun: True}]`` for rows matching ``query_tests``."""
    items = payload.get("reruns") if isinstance(payload, dict) else (
        payload if isinstance(payload, list) else None)
    if not isinstance(items, list):
        return []
    wanted = {t.casefold() for t in query_tests if isinstance(t, str) and t.strip()}
    by_key: dict[str, dict] = {}
    out: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        lab = next((it[k] for k in ("lab_id", "sample_id")
                    if isinstance(it.get(k), (str, int)) and not isinstance(it.get(k), bool)), None)
        lab = str(lab).strip() if lab is not None else ""
        if not cs_rules.valid_sample_name(lab):
            continue
        tname = it.get("test_name") if isinstance(it.get("test_name"), str) else ""
        tname = tname.strip()[:200]
        if wanted and tname.casefold() not in wanted:
            continue
        key = lab.casefold()
        if key in by_key:
            row = by_key[key]
            if tname and tname not in row["tests"]:
                row["tests"] = (row["tests"] + [tname])[:40]
        else:
            row = {"lab_id": lab, "tests": [tname] if tname else [], "rerun": True}
            created = it.get("created_at")
            if isinstance(created, str) and created.strip():
                row["logged_at"] = created.strip()[:32]
            by_key[key] = row
            out.append(row)
    out.sort(key=lambda row: _lab_id_sort_key(row["lab_id"]))
    return out


def _merge_samples(primary: list, extra: list) -> list:
    """Merge rerun/add-on samples into the primary sample list without dupes."""
    if not extra:
        return primary
    out = [dict(r, tests=list(r["tests"])) for r in primary]
    by_key = {r["lab_id"].casefold(): r for r in out}
    for it in extra:
        key = it["lab_id"].casefold()
        if key in by_key:
            row = by_key[key]
            row["tests"] = (row["tests"] + [t for t in it["tests"] if t not in row["tests"]])[:40]
            if it.get("rerun"):
                row["rerun"] = True
                row.pop("resulted", None)  # pending rerun means it still needs to run
        elif len(out) < MAX_SAMPLES:
            row = dict(it, tests=list(it["tests"]))
            by_key[key] = row
            out.append(row)
    out.sort(key=lambda row: _lab_id_sort_key(row["lab_id"]))
    return out


def _fetch(url: str, headers: Optional[Mapping] = None) -> Any:
    hdrs = {"Accept-Encoding": "gzip"}
    if headers:
        hdrs.update(headers)
    return lem_machines.fetch_json(url, timeout=TIMEOUT_SECONDS, max_bytes=LABVISION_MAX_BYTES,
                                   headers=hdrs)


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


def _ask(url: str, credential, fetch: Optional[Callable], normaliser: Callable, what: str,
         on_rejected: Optional[Callable[[], Any]]):
    """One authenticated read: ``(data, None)``, ``(None, _EXPIRED)`` when
    LabVision ended the sign-in (``on_rejected`` called), else ``(None, the
    error sentence)``."""
    try:
        return normaliser((fetch or _fetch)(url, {"Authorization": "Bearer " + credential.token})), None
    except urllib.error.HTTPError as exc:
        if _signed_in_refusal(exc):
            log.info("LabVision refused the sign-in of %s; asking for a new one", credential.name)
            if on_rejected is not None:
                try:
                    on_rejected()
                except Exception:  # noqa: BLE001
                    log.exception("could not drop a refused LabVision sign-in")
            return None, _EXPIRED
        return None, ERR_UNREACHABLE
    except lem_machines.Unreadable as exc:
        log.warning("LabVision %s unreadable: %s", what, exc)
        return None, ERR_UNREADABLE
    except Exception as exc:  # noqa: BLE001 - network, deadline
        log.warning("LabVision %s failed: %s", what, type(exc).__name__)
        return None, ERR_UNREACHABLE


def _ask_optional(url: str, credential, fetch: Optional[Callable],
                  on_rejected: Optional[Callable[[], Any]]):
    """Best-effort authenticated GET for optional LabCore metadata endpoints
    (``/api/viewer-config``, ``/api/catalog``, ``/api/reruns``). Returns
    ``(payload, status)`` where status is ``'ok'``, ``'missing'`` (404/405),
    ``'expired'`` (401/signin 403), or ``'error'``. Never trips ``_failed``."""
    try:
        data = (fetch or _fetch)(url, {"Authorization": "Bearer " + credential.token})
        return (data if isinstance(data, (dict, list)) else None), "ok"
    except urllib.error.HTTPError as exc:
        if _signed_in_refusal(exc):
            log.info("LabVision refused the sign-in of %s; asking for a new one", credential.name)
            if on_rejected is not None:
                try:
                    on_rejected()
                except Exception:  # noqa: BLE001
                    log.exception("could not drop a refused LabVision sign-in")
            return None, "expired"
        if exc.code in (404, 405, 501):
            return None, "missing"
        return None, "error"
    except Exception:  # noqa: BLE001
        return None, "error"


def _load_optional_cached(cache_dict: dict, base: str, path: str, credential,
                          fetch: Optional[Callable], on_rejected: Optional[Callable[[], Any]]):
    with _lock:
        hit = cache_dict.get(base)
    if hit is not None and _clock() - hit[0] <= NAMES_CACHE_SECONDS:
        return hit[1], "ok"
    data, status = _ask_optional(f"{base}{path}", credential, fetch, on_rejected)
    if status == "expired":
        return None, "expired"
    if status in ("ok", "missing"):
        with _lock:
            cache_dict[base] = (_clock(), data if status == "ok" else None)
    return (data if status == "ok" else (hit[1] if hit is not None else None)), status


def _sign_in(reason: str, hit, db, *, start: Optional[date] = None, end: Optional[date] = None) -> dict:
    out = {"samples": _annotate(hit[1], db) if hit is not None else [],
           "source": "cached" if hit is not None else "unavailable",
           "error": SIGN_IN_WORDS[reason],
           "sign_in": {"reason": reason, "can_sign_in": reason != "elsewhere"}}
    if start is not None and end is not None:
        out["range"] = {"start": start.isoformat(), "end": end.isoformat()}
    return out


def _annotate(samples: list, db) -> list:
    """Each sample with ``already_run``: "Ran on GC-1 2026-11-30" when the hub
    has a final run of that Lab ID (any instrument), else None."""
    import sequences
    with store.connection(db) as conn:
        ran = sequences.already_run(conn, [s["lab_id"] for s in samples])
    return [dict(s, already_run=ran.get(s["lab_id"])) for s in samples]


def samples_for_range(start: date, end: date, *, db=None, now=None, fetch: Optional[Callable] = None,
                      credential=None, missing: str = "none",
                      on_rejected: Optional[Callable[[], Any]] = None,
                      tests: Optional[Iterable[str]] = None,
                      expand_aliases: bool = True,
                      include_reruns: bool = True) -> dict:
    """v10.5.1: LabVision samples across ``start..end`` (inclusive, at most
    ``MAX_RANGE_DAYS`` days). When ``expand_aliases`` is true, expands the GC's
    chosen tests using LabVision's own merged column rules (``/api/viewer-config``
    and ``/api/catalog``) so legacy/non-ASTM test names are never missed. When
    ``include_reruns`` is true, merges pending add-on/rerun samples from
    ``/api/reruns?start=S&end=E&pending=1``."""
    if not isinstance(start, date) or not isinstance(end, date):
        raise BadRequest("start and end must be YYYY-MM-DD")
    if start > end:
        raise BadRequest("start must be on or before end")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise BadRequest(f"Date range can be at most {MAX_RANGE_DAYS} days.")
    if missing not in ("none", "admin"):
        missing = "none"
    tests = tuple(tests) if tests else D2887_TESTS
    import settings
    db = _db(db)
    base = resolve_url(settings.load_settings())
    # Single-day legacy key kept identical when expand_aliases/include_reruns are off
    if start == end and not expand_aliases and not include_reruns:
        key = (base, start.isoformat(), tests)
    else:
        key = (base, start.isoformat(), end.isoformat(), tests, bool(expand_aliases), bool(include_reruns))
    range_info = {"start": start.isoformat(), "end": end.isoformat()}
    with _lock:
        hit = _cache.get(key)
    if hit is not None and _clock() - hit[0] <= CACHE_SECONDS:
        out = {"samples": _annotate(hit[1], db), "source": "live"}
        if len(hit) > 2:
            out["expanded_tests"] = list(hit[2])
            out["range"] = range_info
        return out
    if credential is None:
        return _sign_in(missing, hit, db, start=start if (expand_aliases or include_reruns or start != end) else None,
                        end=end if (expand_aliases or include_reruns or start != end) else None)
    if labcore_auth.origin_of(base) != getattr(credential, "origin", None):
        return _sign_in("elsewhere", hit, db, start=start if (expand_aliases or include_reruns or start != end) else None,
                        end=end if (expand_aliases or include_reruns or start != end) else None)
    with _lock:
        failed = _failed.get(base)
    if failed is not None and _clock() - failed[0] < RETRY_AFTER_FAILURE_SECONDS:
        if hit is not None:
            out = {"samples": _annotate(hit[1], db), "source": "cached", "error": failed[1]}
            if len(hit) > 2:
                out["expanded_tests"] = list(hit[2])
                out["range"] = range_info
            return out
        out = {"samples": [], "source": "unavailable", "error": failed[1]}
        if expand_aliases or include_reruns or start != end:
            out["range"] = range_info
        return out

    query_tests = tests
    extra_aliases: list[str] = []
    if expand_aliases:
        vcfg, st1 = _load_optional_cached(_viewer_config, base, VIEWER_CONFIG_PATH, credential, fetch, on_rejected)
        if st1 == "expired":
            return _sign_in("expired", hit, db, start=start, end=end)
        cat, st2 = _load_optional_cached(_catalog, base, CATALOG_PATH, credential, fetch, on_rejected)
        if st2 == "expired":
            return _sign_in("expired", hit, db, start=start, end=end)
        alias_map, known_names = build_alias_map(vcfg, cat)
        with _lock:
            cached_names = _names.get(base)
        if cached_names is not None:
            known_names = set(known_names) | set(cached_names[1])
        query_tests = expand_test_aliases(tests, alias_map, available_names=known_names)
        chosen_lower = {t.casefold() for t in tests}
        extra_aliases = [t for t in query_tests if t.casefold() not in chosen_lower]

    rerun_samples: list = []
    if include_reruns:
        with _lock:
            rp = _reruns_probe.get(base)
        probe_supported = not (rp is not None and _clock() - rp[0] <= NAMES_CACHE_SECONDS and rp[1] is False)
        if probe_supported:
            rquery = urllib.parse.urlencode([("start", start.isoformat()), ("end", end.isoformat()), ("pending", "1")])
            rdata, rst = _ask_optional(f"{base}{RERUNS_PATH}?{rquery}", credential, fetch, on_rejected)
            if rst == "expired":
                return _sign_in("expired", hit, db, start=start, end=end)
            if rst == "missing":
                with _lock:
                    _reruns_probe[base] = (_clock(), False)
            elif rst == "ok" and rdata is not None:
                with _lock:
                    _reruns_probe[base] = (_clock(), True)
                rerun_samples = normalise_reruns(rdata, query_tests)

    query = urllib.parse.urlencode([("start", start.isoformat()), ("end", end.isoformat())]
                                   + [("test", t) for t in query_tests])
    what = f"samples for {start}" if start == end else f"samples for {start}..{end}"
    samples, error = _ask(f"{base}{PATH}?{query}", credential, fetch, normalise, what, on_rejected)
    if error is _EXPIRED:
        return _sign_in("expired", hit, db, start=start if (expand_aliases or include_reruns or start != end) else None,
                        end=end if (expand_aliases or include_reruns or start != end) else None)
    if error is None:
        if rerun_samples:
            samples = _merge_samples(samples, rerun_samples)
        with _lock:
            _failed.pop(base, None)
            if start == end and not expand_aliases and not include_reruns:
                _cache[key] = (_clock(), samples)
            else:
                _cache[key] = (_clock(), samples, tuple(extra_aliases))
            while len(_cache) > CACHE_DAYS:              # drop the date asked longest ago
                del _cache[min(_cache, key=lambda k: _cache[k][0])]
        out = {"samples": _annotate(samples, db), "source": "live"}
        if expand_aliases or include_reruns or start != end:
            out["expanded_tests"] = extra_aliases
            out["range"] = range_info
        return out
    with _lock:
        _failed[base] = (_clock(), error)
    if hit is not None:
        out = {"samples": _annotate(hit[1], db), "source": "cached", "error": error}
        if len(hit) > 2:
            out["expanded_tests"] = list(hit[2])
            out["range"] = range_info
        return out
    out = {"samples": [], "source": "unavailable", "error": error}
    if expand_aliases or include_reruns or start != end:
        out["range"] = range_info
    return out


def samples_for_date(day: date, *, db=None, now=None, fetch: Optional[Callable] = None,
                     credential=None, missing: str = "none",
                     on_rejected: Optional[Callable[[], Any]] = None,
                     tests: Optional[Iterable[str]] = None) -> dict:
    """``{"samples": [...], "source": live|cached|unavailable, "error"?,
    "sign_in"?: {reason, can_sign_in}}``. Single-day direct read (exact
    chosen tests only); the HTTP route calls ``samples_for_range`` so aliases
    and pending reruns are included."""
    if not isinstance(day, date):
        raise BadRequest("date must be YYYY-MM-DD")
    return samples_for_range(day, day, db=db, now=now, fetch=fetch, credential=credential,
                             missing=missing, on_rejected=on_rejected, tests=tests,
                             expand_aliases=False, include_reruns=False)


# ── v10.2: LabVision's own list of tests (the picker) ───────────────────────

def _names_sign_in(reason: str, hit) -> dict:
    return {"tests": list(hit[1]) if hit is not None else [],
            "source": "cached" if hit is not None else "unavailable",
            "error": NAMES_SIGN_IN_WORDS[reason],
            "sign_in": {"reason": reason, "can_sign_in": reason != "elsewhere"}}


def list_tests(*, credential=None, missing: str = "none", fetch: Optional[Callable] = None,
               on_rejected: Optional[Callable[[], Any]] = None) -> dict:
    """``{"tests": [...], "source": live|cached|unavailable, "error"?,
    "sign_in"?}``: every test LabVision has recorded (``GET /api/test-names``),
    asked with the person's own sign-in by the same rules as
    ``samples_for_date``. Names only (never a sample, never a customer)."""
    if missing not in ("none", "admin"):
        missing = "none"
    import settings
    base = resolve_url(settings.load_settings())
    with _lock:
        hit = _names.get(base)
    if hit is not None and _clock() - hit[0] <= NAMES_CACHE_SECONDS:
        return {"tests": list(hit[1]), "source": "live"}
    if credential is None:
        return _names_sign_in(missing, hit)
    if labcore_auth.origin_of(base) != getattr(credential, "origin", None):
        return _names_sign_in("elsewhere", hit)
    with _lock:
        failed = _failed.get(base)
    if failed is not None and _clock() - failed[0] < RETRY_AFTER_FAILURE_SECONDS:
        error = failed[1]
    else:
        names, error = _ask(f"{base}{NAMES_PATH}", credential, fetch, normalise_names,
                             "tests", on_rejected)
        if error is _EXPIRED:
            return _names_sign_in("expired", hit)
        if error is None:
            with _lock:
                _failed.pop(base, None)
                _names[base] = (_clock(), names)
            return {"tests": list(names), "source": "live"}
        with _lock:
            _failed[base] = (_clock(), error)
    if hit is not None:
        return {"tests": list(hit[1]), "source": "cached", "error": error}
    return {"tests": [], "source": "unavailable", "error": error}
