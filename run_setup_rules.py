"""The run setup checklist (spec §14, master plan §3.8). Pure: ``items``
derives the ten items from facts ``run_setup.py`` gathers; ``control_gate``
is what the gate's ``control_ok``/``control_item`` come from.

Each item is ``{"item", "title", "done", "detail", "who", "blocked_by",
"action"}``. ``blocked_by`` is the item that has to be done first (``None``
when done, or when nothing blocks it). ``action`` is what the page offers:
``"bridge"`` (the bridge switch), ``"log-bridge"`` (v9.1: the "Read
ChemStation's log" switch, item 1 while the DDE bridge is locked),
``"settings"`` (tray and vials),
``"use-cs-name"`` (save the name ChemStation reported as ``cs_settings``
``cs_inst_name``), ``"lem-machine"`` (the instrument page's LEM machine),
``"qc-columns"``
(pair LEM's tests with result columns), ``"alerts"`` (Settings → Alerts),
``"tick"`` (tick or untick), ``"trial"`` (open the trial, then tick),
``"control"`` (the remote control switch), or ``None``.
"""
from __future__ import annotations

from collections.abc import Mapping

ITEMS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
CONTROL_ITEMS = (1, 2, 3, 5, 8)      # re-derived every time; any failing -> gate control-off
# v9.5.1 (Ryan: "alerts should not stop GC setup"): item 6 (Alerts) is recommended,
# never needed: the trial and the switch don't wait on it (a reminder on item 10)
TRIAL_ITEMS = (1, 2, 3, 4, 5, 7, 8)
SWITCH_ITEMS = (1, 2, 3, 4, 5, 7, 8, 9)
BLOCK_MAX_AGE_S = 300                # an older ChemStation block does not count
TRIAL_OPS = ("load-method", "run-vial", "pause", "abort")
TITLES = {
    1: "Bridge on",
    2: "ChemStation found",
    3: "Status reads right",
    4: "Tray and vials",
    5: "QC check matches LEM",
    6: "Alerts",
    7: "A week of runs watched",
    8: "Allowed at the PC",
    9: "Each control tried once, with someone at the PC",
    10: "Remote control on",
}
WHO = {
    1: "Admin, on this page (sent to the GC PC)",
    2: "Automatic",
    3: "Automatic",
    4: "Admin",
    5: "Automatic (an admin pairs the columns here)",
    6: "Anyone signed in (Settings → Alerts)",
    7: "Admin tick, name logged",
    8: "The person at the GC PC (tray: Allow remote control)",
    9: "Admin tick, name logged",
    10: "Admin; the switch unlocks when the rest of the setup is done",
}
# v9.1 (spec §24): while the DDE bridge is locked (as shipped), item 1 is the
# switch that has the GC PC read ChemStation's own log; the lock's reason moves
# to item 9 (remote control stays off).
LOG_TITLE = "Read ChemStation's log"
LOG_OFF_TEXT = ("Turn this on to have the GC PC read ChemStation's own log: the hub sees "
                "ChemStation's state, and nothing is ever sent to ChemStation.")
BRIDGE_WORDS = {
    "no-chemstation": "ChemStation is not running on the GC PC.",
    "dde-error": "ChemStation does not answer over DDE.",
    "cp-busy-stuck": "ChemStation has been busy for too long.",
}


# v9.4 (spec §27), v9.5 (spec §28): while DDE stays locked, remote control
# goes through the GC Hub macro in ChemStation (v9.4: its command line, gone).
# Part 3 opens once the GC's agent says the macro runs (the block's ``macro``
# "ok", fresh); item 9 is then the four phase-0 steps, each recorded with the
# person who was at the GC (cs_checklist items 95-98, ``note`` = that
# person); it is done when all four are. The steps prove the route on that GC:
# v9.4's records (91-94, over the command line) don't count for the macro (a
# rollback to v9.4 still reads them).
PHASE0_STEPS = (
    ("Read the sequence table", "--read-table"),
    ("Write a 2-line test table and read it back, without running it", "--write-test-table"),
    ("Run the test table once and see ChemStation stop by itself after it, with someone at "
     "the GC and vials 1 and 2 loaded", "--run-test"),
    ("Start it again and abort it during the blank, then put the lab's table back",
     "--run-test, then --stop-test during the blank"),
)
STEP_ITEMS = {1: 95, 2: 96, 3: 97, 4: 98}        # v9.4's were 91-94
STEPS_TITLE = "The four remote-control steps, with someone at the GC"
LOCK_TEXT = "Remote control is locked: {why}."
# v9.5: each reason the lock can give, and its entry on the Help page (/help#<anchor>,
# "Why is remote control locked?"); the agent's tray links the same entries
LOCK_HELP = {
    "not-reporting": "lock-not-reporting",
    "agent-old": "lock-agent-old",
    "log-off": "lock-not-reporting",
    "not-installed": "lock-not-installed",
    "not-restarted": "lock-not-restarted",
    "closed": "lock-closed",
    "offline": "lock-offline",
    "stopped": "lock-stopped",
    "remote-control": "lock-remote-control",
    "starting": "lock-starting",                  # v9.5.1
}
# the agent's macro state -> (reason, plain words); a detail the agent sent is added
MACRO_LOCKS = {
    "not-installed": ("not-installed", "the GC Hub macro isn't installed in ChemStation on the "
                                       "GC PC: install it here (Install on the GC) or from the "
                                       "agent's tray at the PC"),
    "installed-not-running": ("not-restarted", "the GC Hub macro is installed but hasn't "
                                               "started: restart ChemStation once on the GC PC, "
                                               "when no run is going"),
    "closed": ("closed", "ChemStation is closed on the GC PC"),
    # v9.5.1 (GC-2, 2026-12-07): ChemStation just opened; the macro's first heartbeat comes
    # about 20-25 s later
    "starting": ("starting", "the GC Hub macro is starting on the GC PC: it usually starts "
                             "about 20 s after ChemStation opens"),
    "offline": ("offline", "ChemStation on the GC PC is an offline (data analysis) session; the "
                           "GC Hub macro runs only in the online one"),
    "stopped": ("stopped", "the GC Hub macro stopped on the GC PC"),
    "stale": ("stopped", "the GC Hub macro isn't answering: ChemStation may be busy or stuck"),
}
MACRO_STATES = ("ok",) + tuple(MACRO_LOCKS)      # cs_status.MACRO_STATES (pinned by a test)


# v9.2 (spec §25): the setup page's line titles (GCUi's), for what the hub says
# about a run setup item (a refusal, a held gate): never "item <n>"
LINE_TITLES = {
    1: "Read ChemStation's log",
    2: "ChemStation's log found (and its name matching the hub's)",
    3: "Status shows right",
    4: "Tray and vials",
    5: "QC check paired with LEM",
    6: "Alerts set up",
    7: "A week of runs watched",
    8: "Allowed at the PC",
    9: "Each control tried once",
    10: "Remote control on",
}


# v9.5.1: the page's part for each line (Ryan read "next: item 6" as the page's numbering)
LINE_PARTS = {1: 2, 2: 2, 3: 2, 5: 2, 6: 2, 4: 3, 7: 3, 8: 3, 9: 3, 10: 3}
ALERTS_REMINDER = ("No phone or computer gets alerts yet: you won't hear about a failed QC or "
                   "a stuck run. Settings → Alerts.")


def line_ref(n: int) -> str:
    """A run setup item as the page shows it: "Allowed at the PC (part 3)"."""
    part = LINE_PARTS.get(n)
    return LINE_TITLES.get(n, "a setup line") + (f" (part {part})" if part else "")


def lines_text(numbers) -> str:
    """Run setup items as the setup page's lines: "A, B and C"."""
    titles = [LINE_TITLES.get(n, "a setup line") for n in numbers]
    if len(titles) <= 1:
        return titles[0] if titles else ""
    return ", ".join(titles[:-1]) + " and " + titles[-1]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _tick(ticks, item: int) -> dict | None:
    if not isinstance(ticks, Mapping):
        return None
    record = ticks.get(item, ticks.get(str(item)))
    return record if isinstance(record, Mapping) and record.get("done_at") else None


def _ticked_by(record: Mapping) -> str:
    who = _text(record.get("done_by")) or "someone"
    return f" Ticked by {who} on {record.get('done_at')}."


def _short(test: str) -> str:
    return test.rsplit(",", 1)[-1].strip() or test


def _num(value) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return format(value, ".2f")
    return "no value"


def _try_text(op: str, record) -> str:
    if not isinstance(record, Mapping):
        return f"{op}: not tried yet"
    state = _text(record.get("state")) or "tried"
    when = _text(record.get("finished_at")) or _text(record.get("at")) or _text(
        record.get("issued_at"))
    return f"{op}: {state}" + (f" {when}" if when else "")


def _fresh_block(g):
    block = g("block") if isinstance(g("block"), Mapping) else None
    age = g("block_age_s")
    sane = (isinstance(age, (int, float)) and not isinstance(age, bool)
            and age == age and 0 <= age < 10 ** 9)
    return block if (block is not None and sane and age <= BLOCK_MAX_AGE_S) else None


def macro_running(f: Mapping) -> bool:
    """v9.5: the GC's agent reads ChemStation's log and says the GC Hub macro
    runs in ChemStation (fresh). A v9.4 agent's command line counts for nothing."""
    block = _fresh_block(f.get)
    return bool(block and block.get("bridge") == "ok" and block.get("macro") == "ok")


def _lock(reason: str, why: str) -> dict:
    return {"reason": reason, "text": LOCK_TEXT.format(why=why.rstrip(".")),
            "help": "/help#" + LOCK_HELP[reason]}


def control_lock(f: Mapping) -> dict | None:
    """v9.5: part 3's lock, ``{reason, text, help}`` (``help``: the Help page's
    entry for it), or None. Only while DDE is locked (``bridge_locked``). The
    real cause first: the GC PC silent, its agent too old, the macro's own
    state (closed beats "not answering"), the log not read, then the tray's
    Allow remote control. Never "remote control is off" when the macro is why."""
    g = f.get
    if _text(g("bridge_locked")) is None:
        return None
    block = g("block") if isinstance(g("block"), Mapping) else None
    if block is None:
        return _lock("not-reporting", "the GC PC's agent hasn't reported yet")
    if _fresh_block(g) is None:
        return _lock("not-reporting", "the GC PC hasn't reported for a while (its agent may be "
                                      "updating, or the PC is off)")
    if "macro" not in block:
        if block.get("service") == "log":
            return _lock("agent-old", "the GC PC's agent is older than v9.5, which runs remote "
                                      "control through the GC Hub macro: update the agent")
        return _lock("log-off", "the GC PC isn't reading ChemStation's log (Read ChemStation's "
                                "log, part 2)")
    state = block.get("macro")
    if state in MACRO_LOCKS:
        reason, why = MACRO_LOCKS[state]
        detail = _text(block.get("macro_detail"))
        if detail and state in ("stopped", "not-installed", "installed-not-running", "stale"):
            why = f"{why} ({detail.rstrip('.')})"
        return _lock(reason, why)
    if state != "ok":
        return _lock("not-reporting", "the GC PC's agent hasn't said whether the GC Hub macro "
                                      "runs yet")
    if block.get("bridge") != "ok":
        return _lock("log-off", "the GC PC isn't reading ChemStation's log (Read ChemStation's "
                                "log, part 2)")
    if block.get("control_enabled") is not True:
        return _lock("remote-control", "Allow remote control is off at the GC PC: someone at "
                                       "the PC turns it on in the agent's tray")
    return None


def control_locked(f: Mapping) -> str | None:
    """Part 3's lock in plain words (``control_lock``'s text), or None."""
    lock = control_lock(f)
    return lock["text"] if lock else None


PERSON_STEPS = (3, 4)          # the test runs: someone at the GC, named


def _step_record(ticks, n: int) -> dict | None:
    rec = _tick(ticks, STEP_ITEMS[n])
    if rec is None or (n in PERSON_STEPS and not _text(rec.get("note"))):
        return None
    return rec


# stage-2 review item 6: what phase 0 decides, and the safe values (cs_settings.DEFAULTS'):
# a step done with other values than the GC's settings now is asked for again
PHASE0_DEFAULTS = {"macro_mode": "cp", "macro_cp_guard": True, "macro_cmd_encoding": "utf-16-le"}
STALE_WORDS = "done with other phase 0 settings: run it again"


def _ran_with(f: Mapping, n: int) -> dict:
    """The phase 0 settings step ``n`` was done with (a record from before they
    were kept: the safe ones)."""
    runs = f.get("step_runs") if isinstance(f.get("step_runs"), Mapping) else {}
    run = runs.get(str(n)) if isinstance(runs.get(str(n)), Mapping) else {}
    used = run.get("done_settings") if isinstance(run.get("done_settings"), Mapping) else {}
    return {k: used.get(k, v) for k, v in PHASE0_DEFAULTS.items()}


def _stale(f: Mapping, n: int) -> bool:
    cur = f.get("phase0_settings")
    if not isinstance(cur, Mapping):
        return False                         # no settings in the facts: nothing to compare
    used = _ran_with(f, n)
    return any(used[k] != cur.get(k, v) for k, v in PHASE0_DEFAULTS.items())


def _step_ok(f: Mapping, n: int) -> dict | None:
    """Step ``n``'s record when it counts: recorded (3 and 4 with who was at the
    GC) and done with the GC's phase 0 settings as they are now."""
    rec = _step_record(f.get("ticks"), n)
    return None if rec is None or _stale(f, n) else rec


def steps_done(f: Mapping) -> bool:
    """v9.4/v9.5: all four phase-0 steps recorded; 3 and 4 with who was at the GC;
    each with phase 0's settings as they are now."""
    return all(_step_ok(f, n) is not None for n in STEP_ITEMS)


def _steps_text(f: Mapping) -> str:
    parts = []
    for n, (title, flag) in enumerate(PHASE0_STEPS, 1):
        rec = _step_ok(f, n)
        who = _text(rec.get("done_by")) or "someone" if rec else None
        at_gc = f", with {rec['note'].strip()} at the GC" if rec and _text(rec.get("note")) else ""
        if rec:
            state = f"done ({who}{at_gc}, {rec.get('done_at')})"
        elif _step_record(f.get("ticks"), n) is not None:
            state = STALE_WORDS
        else:
            state = "not yet"
        parts.append(f"{n}. {title} ({flag}): {state}.")
    return " ".join(parts)


def _item(n: int, done: bool, detail: str, blocked_by: int | None, action: str | None,
          title: str | None = None) -> dict:
    return {"item": n, "title": title or TITLES[n], "done": bool(done), "detail": detail,
            "who": WHO[n], "blocked_by": None if done else blocked_by, "action": action}


def _log_item(g, block, fresh, age, sane) -> dict:
    """Item 1 while the DDE bridge is locked: "Read ChemStation's log"."""
    reading = fresh and block.get("service") == "log" and block.get("bridge") == "ok"
    one = g("log_bridge") is True and reading
    if g("log_bridge") is not True:
        detail = LOG_OFF_TEXT
    elif block is None:
        detail = "Waiting for the GC PC's agent to report ChemStation's log."
    elif not fresh:
        minutes = int(age // 60) if sane else None
        detail = (f"The GC PC's last ChemStation report is {minutes} min old." if minutes is not None
                  else "The GC PC's last ChemStation report has no time.")
    elif block.get("service") != "log":
        detail = ("The GC PC isn't reading the log yet; it starts when its agent (v9.1 or later) "
                  "next checks in.")
    elif block.get("bridge") != "ok":
        why = _text(block.get("detail")) or BRIDGE_WORDS.get(block.get("bridge"),
                                                              "ChemStation was not found.")
        detail = f"The GC PC can't read ChemStation's log: {why.rstrip('.')}."
    else:
        detail = "The GC PC reads ChemStation's log."
    return _item(1, one, detail, None, "log-bridge", title=LOG_TITLE)


def items(f: Mapping) -> list[dict]:
    """The ten checklist items (spec §14's table) from ``f``.

    ``f`` keys: ``bridge_locked`` (``cs_rules.BRIDGE_LOCKED_TEXT`` while the
    v9.0.1 lock holds, else ``None``: item 1 is then never done and says why),
    ``bridge_enabled``, ``block`` (the agent's ``chemstation``
    dict or ``None``), ``block_age_s``, ``inst_name`` (the name the hub sends
    as a run's ``instrument_name``: ``cs_settings`` ``cs_inst_name``, else the
    instrument's display name), ``cs_inst_name`` (the name ChemStation
    reported, ``_InstName$``: the block's ``inst_name``), ``timeline_starts``,
    ``timeline_ends``, ``timeline_days``, ``settings_complete``, ``lem_uid``, ``qc_name``, ``targets`` (LEM's test
    names for the QC sample), ``pairing`` (``qc_gate.pairing_check``'s list,
    ``[]`` when LEM has no answer), ``ever_matched`` (``{test: bool}``),
    ``alerts_ready``, ``ticks`` (``{item: {done_by, done_at}}``), ``consent``
    (``bool | None``), ``trial`` (``{until, by}`` or ``None``), ``tries``
    (``{op: request row}``), ``control_enabled``. Missing keys count as
    "not known yet".
    """
    g = f.get
    block = g("block") if isinstance(g("block"), Mapping) else None
    age = g("block_age_s")
    sane = (isinstance(age, (int, float)) and not isinstance(age, bool)
            and age == age and 0 <= age < 10 ** 9)          # not NaN, inf, negative or absurd
    fresh = block is not None and sane and age <= BLOCK_MAX_AGE_S
    out: list[dict] = []

    # 1 Bridge on; v9.1: while the bridge lock holds, "Read ChemStation's log"
    locked = _text(g("bridge_locked"))
    if locked is not None:
        out.append(_log_item(g, block, fresh, age, sane))
    one = out[0]["done"] if out else (g("bridge_enabled") is True and fresh
                                      and block.get("bridge") != "disabled")
    if locked is not None:
        detail = None
    elif g("bridge_enabled") is not True:
        detail = "Turn the bridge on here; the hub sends it to the GC PC."
    elif block is None:
        detail = "Waiting for the GC PC's agent to report ChemStation's status."
    elif not fresh:
        minutes = int(age // 60) if sane else None
        detail = (f"The GC PC's last ChemStation report is {minutes} min old." if minutes is not None
                  else "The GC PC's last ChemStation report has no time.")
    elif block.get("bridge") == "disabled":
        detail = "The GC PC still reports its bridge off; it turns on when the agent next checks in."
    else:
        detail = "The GC PC reports ChemStation's status."
    if locked is None:
        out.append(_item(1, one, detail, None, "bridge"))

    # 2 ChemStation found
    bridge = block.get("bridge") if block else None
    hub_name, cs_name = _text(g("inst_name")), _text(g("cs_inst_name"))
    names_match = (hub_name is not None and cs_name is not None
                   and cs_name.strip().casefold() == hub_name.strip().casefold())
    # coordinator: the agent refuses every vial while the names differ, so
    # item 2 (a control item) needs them to match
    two = one and bridge == "ok" and names_match
    if not one:
        detail = "Waits for " + line_ref(1) + "."
    elif bridge != "ok":
        detail = BRIDGE_WORDS.get(bridge, "ChemStation was not found.")
    else:
        service = _text(block.get("service"))
        detail = ("Reading ChemStation's log." if service == "log"
                  else f"Found ChemStation ({service})." if service else "Found ChemStation.")
        if cs_name is None:
            detail += " It did not report an instrument name."
        elif names_match:
            detail += f" Its instrument name, {cs_name}, matches."
        elif hub_name is not None:
            detail += (f" Its instrument name is {cs_name}, but the hub sends {hub_name}: "
                       "the GC PC will refuse vials until they match.")
    # the page offers "Use '<name>'", which saves it as cs_settings cs_inst_name
    offer = one and bridge == "ok" and cs_name is not None and not names_match
    out.append(_item(2, two, detail, None if one else 1, "use-cs-name" if offer else None))

    # 3 Status reads right
    starts, ends = _count(g("timeline_starts")), _count(g("timeline_ends"))
    acq = _text(block.get("acq_status")) if block else None
    method = _text(block.get("method")) if block else None
    three = two and acq is not None and method is not None and starts >= 1 and ends >= 1
    if not two:
        detail = "Waits for " + line_ref(2) + "."
    elif acq is None or method is None:
        detail = "ChemStation's ACQSTATUS$ or method did not read."
    else:
        detail = (f"ACQSTATUS$ reads {acq}, method {method}. The timeline holds "
                  f"{_plural(starts, 'run start')} and {_plural(ends, 'run end')}.")
        if starts < 1 or ends < 1:
            detail += " Waiting for a run to start and end on the GC."
    out.append(_item(3, three, detail, None if two else 2, None))

    # 4 Tray and vials
    four = g("settings_complete") is True
    out.append(_item(4, four, "Saved." if four else
                     "Save the tray size, the Blank, QC and CAL vials, the CAL name and the "
                     "default method.", None, "settings"))

    # 5 QC check matches LEM
    targets = [t for t in (g("targets") or ()) if isinstance(t, str)]
    pairing = [p for p in (g("pairing") or ()) if isinstance(p, Mapping)]
    ever = g("ever_matched") if isinstance(g("ever_matched"), Mapping) else {}
    differs = [p for p in pairing if p.get("state") == "differs"]
    matched = [t for t in targets if ever.get(t) is True]
    five = (bool(_text(g("lem_uid"))) and bool(_text(g("qc_name"))) and bool(targets)
            and not differs and len(matched) == len(targets))
    action = "qc-columns"
    if not _text(g("lem_uid")):
        detail, action = "Choose this GC's LEM machine on the instrument page.", "lem-machine"
    elif not _text(g("qc_name")) or not targets:
        detail = "LEM names no QC sample with tests for this machine."
    elif differs:
        parts = []
        for p in differs:
            test = str(p.get("test", ""))
            line = (f"{_short(test)}: LEM's last QC was {_num(p.get('lem_value'))}, "
                    f"the hub's {p.get('column') or 'unpaired column'} reads {_num(p.get('hub_raw'))}")
            if p.get("matching_column"):
                line += f"; {p['matching_column']} matches"
            parts.append(line + ".")
        detail = " ".join(parts)
    elif len(matched) < len(targets):
        detail = (f"{len(matched)} of {_plural(len(targets), 'QC test')} have matched LEM so far; "
                  "waiting for a QC that LEM and the hub both have.")
    else:
        detail = f"All {_plural(len(targets), 'QC test')} match LEM."
    out.append(_item(5, five, detail, None, action))

    # 6 Alerts (v9.3, spec §26: Web Push): a device has alerts on and a test reached it
    six = g("alerts_ready") is True
    out.append(_item(6, six, "A computer or phone has alerts on and a test reached it." if six else
                     "Turn alerts on for this computer or phone in Settings → Alerts, then Send test.",
                     None, "alerts"))

    # 7 A week of runs watched
    tick7 = _tick(g("ticks"), 7)
    days = _count(g("timeline_days"))
    detail = (f"The timeline holds {_plural(days, 'day')} and {_plural(starts, 'run')}; "
              "compare it with ChemStation's logbook, then tick.")
    if tick7:
        detail += _ticked_by(tick7)
    out.append(_item(7, tick7 is not None, detail, None if three else 3, "tick"))

    # 8 Allowed at the PC
    consent = g("consent")
    eight = one and consent is True
    if not one:
        detail = "Waits for " + line_ref(1) + "."
    elif consent is True:
        detail = "Allow remote control is on at the GC PC."
    elif consent is False:
        detail = "Turn on Allow remote control in the agent's tray on the GC PC."
    else:
        detail = "The GC PC has not said whether remote control is allowed."
    out.append(_item(8, eight, detail, None if one else 1, None))

    # 9 Each control tried once; v9.4/v9.5 while DDE is locked: the four phase-0 steps
    done_1_8 = [i["done"] for i in out if i["item"] in TRIAL_ITEMS]
    first_open = next((i["item"] for i in out if not i["done"] and i["item"] in TRIAL_ITEMS), None)
    if locked is not None:
        lock = control_locked(f)
        nine = lock is None and steps_done(f)
        detail = lock if lock is not None else _steps_text(f)
        out.append(_item(9, nine, detail, first_open, None if lock is not None else "steps",
                         title=STEPS_TITLE))
        return _item_10(g, out)
    tick9 = _tick(g("ticks"), 9)
    missing = []
    if block is None or block.get("vial_supported") is not True:
        missing.append("the vial variable")
    if block is None or block.get("abort_supported") is not True:
        missing.append("the abort command")
    parts = [locked] if locked is not None else []      # v9.1: the lock's reason lives here
    if missing and tick9 is None and locked is None:
        parts.append(f"Blocked by phase 0: {' and '.join(missing)} "
                     f"{'is' if len(missing) == 1 else 'are'} not confirmed on this ChemStation yet.")
    trial = g("trial") if isinstance(g("trial"), Mapping) else None
    if trial:
        parts.append(f"Trial open until {trial.get('until')}"
                     + (f" ({_text(trial.get('by'))})" if _text(trial.get("by")) else "") + ".")
    tries = g("tries") if isinstance(g("tries"), Mapping) else {}
    parts.append("; ".join(_try_text(op, tries.get(op)) for op in TRIAL_OPS) + ".")
    if tick9:
        parts.append(_ticked_by(tick9).strip())
    if tick9:
        action = "tick"
    elif all(done_1_8) and not missing and locked is None:
        action = "trial"
    else:
        action = None
    out.append(_item(9, tick9 is not None, " ".join(parts), first_open, action))
    return _item_10(g, out)


def _item_10(g, out: list) -> list:
    # 10 Remote control on: needs SWITCH_ITEMS (v9.5.1: never Alerts, a reminder instead);
    # its words name each line as the page does, never "item <n>"
    first_open_9 = next((i["item"] for i in out if not i["done"] and i["item"] in SWITCH_ITEMS),
                        None)
    alerts = next((i["done"] for i in out if i["item"] == 6), False)
    control = g("control_enabled") is True
    ten = control and first_open_9 is None
    if ten:
        detail = "Remote control is on."
    elif control:
        detail = f"The switch is on, but {line_ref(first_open_9)} is not done."
        if first_open_9 in CONTROL_ITEMS:
            detail += " The GC holds until it is."
    elif first_open_9 is None:
        detail = "Everything it needs is done; an admin can turn remote control on."
    else:
        detail = f"Unlocks when the rest is done. Next: {line_ref(first_open_9)}."
    if not alerts and (control or first_open_9 is None):
        detail += " " + ALERTS_REMINDER
    out.append(_item(10, ten, detail, first_open_9,
                     "control" if control or first_open_9 is None else None))
    return out


def _pair_column(p: Mapping) -> str | None:
    """The result column a LEM test should be read from: a differing test's
    matching column first, else its paired column, else its name's default."""
    import cs_settings
    if p.get("state") == "differs" and _text(p.get("matching_column")):
        return p["matching_column"]
    return _text(p.get("column")) or cs_settings.default_qc_column(str(p.get("test", "")))


def _log_state(g, block, fresh) -> str:
    """Item 1's state while the bridge is locked, as one word for the page."""
    if g("log_bridge") is not True:
        return "off"
    if block is None:
        return "waiting"
    if not fresh:
        return "stale"
    if block.get("service") != "log":
        return "old-agent"
    return "reading" if block.get("bridge") == "ok" else "not-found"


def view(f: Mapping, item_list: list | None = None) -> dict:
    """v9.2 (spec §25): the plain facts the unified setup page words its items
    from. Display and part placement only: ``items``' ``done`` (and so the
    gate) is unchanged. ``found`` is item 2 without the name match (the log is
    read), ``reads`` is item 3 on top of ``found``; the name match is
    ``names_match``, shown in part 3 (it only matters for starting vials)."""
    g = f.get
    item_list = item_list if item_list is not None else items(f)
    done = _done(item_list)
    block = g("block") if isinstance(g("block"), Mapping) else None
    age = g("block_age_s")
    sane = (isinstance(age, (int, float)) and not isinstance(age, bool)
            and age == age and 0 <= age < 10 ** 9)
    fresh = block is not None and sane and age <= BLOCK_MAX_AGE_S
    locked = _text(g("bridge_locked")) is not None
    bridge = block.get("bridge") if block else None
    found = done.get(1, False) and bridge == "ok"
    hub_name, cs_name = _text(g("inst_name")), _text(g("cs_inst_name"))
    acq = _text(block.get("acq_status")) if block else None
    method = _text(block.get("method")) if block else None
    starts, ends = _count(g("timeline_starts")), _count(g("timeline_ends"))
    targets = [t for t in (g("targets") or ()) if isinstance(t, str)]
    pairing = [p for p in (g("pairing") or ()) if isinstance(p, Mapping)]
    ever = g("ever_matched") if isinstance(g("ever_matched"), Mapping) else {}
    log = _log_state(g, block, fresh) if locked else None
    why = None
    if log == "not-found":
        why = (_text(block.get("detail")) or BRIDGE_WORDS.get(bridge, "ChemStation was not found.")
               ).rstrip(".")
    return {
        "log": log,
        "log_minutes": int(age // 60) if log == "stale" and sane else None,
        "log_why": why,
        "found": found,
        "names_match": (hub_name is not None and cs_name is not None
                        and cs_name.casefold() == hub_name.casefold()),
        "cs_name": cs_name, "hub_name": hub_name,
        "reads": found and acq is not None and method is not None and starts >= 1 and ends >= 1,
        "acq_status": acq,
        "sequence_on": bool(block and block.get("sequence_on") in (1, True)),
        "starts": starts, "ends": ends, "days": _count(g("timeline_days")),
        "lem_set": bool(_text(g("lem_uid"))),
        "qc_named": bool(_text(g("qc_name"))) and bool(targets),
        "targets": len(targets),
        "matched": sum(1 for t in targets if ever.get(t) is True),
        "differs": [_short(str(p.get("test", ""))) for p in pairing if p.get("state") == "differs"],
        "pairs": [{"test": _short(str(p.get("test", ""))), "column": _pair_column(p)} for p in pairing],
        "lem_title": _text(g("lem_title")),
        "hub_only": g("hub_only") is True,
        "lem_unreachable": g("lem_unreachable") is True,
        "alerts_ready": g("alerts_ready") is True,
        "settings_complete": g("settings_complete") is True,
        "consent": g("consent") if isinstance(g("consent"), bool) else None,
        # v9.5: the GC Hub macro, part 3's lock (with its Help entry) and the four steps
        "macro": block.get("macro") if isinstance(block, Mapping)
        and block.get("macro") in MACRO_STATES else None,
        "macro_detail": _text(block.get("macro_detail")) if isinstance(block, Mapping) else None,
        "macro_version": _text(block.get("macro_version")) if isinstance(block, Mapping) else None,
        "lock": control_lock(f),
        "macro_setup": _macro_setup_view((g("step_runs") or {}).get("macro")
                                         if isinstance(g("step_runs"), Mapping) else None),
        "steps": [_step_view(f, n) for n in STEP_ITEMS],
        "restore": _restore_view(g("step_runs"), block, g("now_iso")),
    }


def _macro_setup_view(run) -> dict | None:
    """v9.5: the last "Install on the GC" request (check or install) and the
    agent's own words back: ``lines``, ``installable`` (a check) or
    ``installed`` (an install)."""
    if not isinstance(run, Mapping):
        return None
    out = {k: run.get(k) for k in ("action", "request_id", "state", "detail", "error",
                                   "issued_by", "issued_at", "finished_at")}
    result = run.get("result") if isinstance(run.get("result"), Mapping) else {}
    lines = result.get("lines")
    out["lines"] = ([str(x)[:300] for x in lines[:60]] if isinstance(lines, list) else [])
    out["installable"] = result.get("installable") is True
    out["installed"] = result.get("installed") is True
    return out


def _restore_view(runs, block, now_iso=None) -> dict | None:
    """The last "Put the lab's table back" request, or (v9.4 round 3) the GC
    PC's note on why it didn't put the lab's table back by itself, unless a
    request is in hand."""
    run = _run_view((runs or {}).get("restore"), now_iso, "restore")
    note = _text(block.get("table_note")) if isinstance(block, Mapping) else None
    if note and not (run and run.get("state") in ("pending", "delivered", "accepted")):
        return dict(run or {}, state="refused", detail=None, error=note)
    return run


def _run_view(run, now_iso=None, key=None) -> dict | None:
    """The last request for a step from the Setup page, as the page shows it; v9.5.1:
    with the agent's progress, the time so far and the usual time for the step."""
    if not isinstance(run, Mapping):
        return None
    out = {k: run.get(k) for k in ("request_id", "state", "detail", "error", "result",
                                   "issued_by", "issued_at", "finished_at", "person")}
    out.update(_timing(run, now_iso, key))
    return out


def _seconds_between(a, b):
    """Seconds from ISO time ``a`` to ``b`` (both the hub's own UTC stamps), or None."""
    from datetime import datetime
    try:
        return (datetime.fromisoformat(str(b).replace("Z", "+00:00"))
                - datetime.fromisoformat(str(a).replace("Z", "+00:00"))).total_seconds()
    except (TypeError, ValueError):
        return None


def _timing(run, now_iso, key) -> dict:
    """v9.5.1: ``progress`` (the agent's words, while it is on the step), ``running_s``
    (since it took it), ``usual_s`` (the last time it took on this GC, else GC-2's)."""
    live = run.get("state") == "accepted"
    running = _seconds_between(run.get("accepted_at"), now_iso) if live else None
    usual = run.get("usual_s")
    if not isinstance(usual, (int, float)) or usual <= 0:
        usual = USUAL_S.get(str(key)) if key is not None else None
    return {"progress": _text(run.get("progress")) if live else None,
            "running_s": round(running, 1) if running is not None else None,
            "usual_s": usual}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def table_summary(rows, qc_name, ncols, what) -> str | None:
    """v9.5.1 (Ryan: the table read back stretched the page): a table's rows in one
    line, the QC sample said as "the QC sample", never by its name. ``what``: "read"
    (step 1) or "written" (the test table read back)."""
    rows = [r for r in (rows or []) if isinstance(r, Mapping)]
    if not rows:
        return None

    def kind(r):
        name = str(r.get("SampleName") or "").strip()
        if name.casefold() == "blank":
            return "blank"
        if qc_name and name == str(qc_name).strip():
            return "qc"
        return "sample"
    label = {"blank": "Blank", "qc": "the QC sample", "sample": "a sample"}
    first = ", ".join(f"vial {str(r.get('Vial') or '?').strip()} {label[kind(r)]}"
                      for r in rows[:2])
    rest = [kind(r) for r in rows[2:]]
    tail = []
    if rest.count("sample"):
        tail.append(_plural(rest.count("sample"), "sample"))
    if rest.count("blank"):
        tail.append(_plural(rest.count("blank"), "blank"))
    if rest.count("qc"):
        tail.append("the QC sample" + ("" if rest.count("qc") == 1 else
                                       f" {rest.count('qc')} times"))
    head = f"{_plural(len(rows), 'row')} " + ("read" if what == "read" else
                                               "written and read back")
    text = f"{head}: {first}" + (", then " + " and ".join(tail) if tail else "") + "."
    if what == "read":
        text += f" Every column read ({_plural(ncols, 'column')}); nothing was changed."
    return text


# v9.5.1: how long a step usually takes, until it has been done on the GC (GC-2 on v9.5.0:
# reading the table about 75 s, writing the test table 115 s, putting the lab's table
# back 165 s; the test table's run about 40 min; run and abort about 7 min)
USUAL_S = {"1": 75, "2": 115, "3": 40 * 60, "4": 7 * 60, "restore": 165}


def _step_summary(f: Mapping, n: int, run: Mapping) -> str | None:
    """The one line the page shows before its "Show the table" (v9.5.1)."""
    result = run.get("result") if isinstance(run.get("result"), Mapping) else None
    if not result or not isinstance(result.get("rows"), list):
        return None
    runs = f.get("step_runs") if isinstance(f.get("step_runs"), Mapping) else {}
    qc = ((runs.get(str(n)) or {}).get("qc_name") if isinstance(runs.get(str(n)), Mapping)
          else None) or f.get("qc_name")
    cols = result.get("columns")
    ncols = len(cols) if isinstance(cols, Mapping) else len(result["rows"][0]) if \
        result["rows"] and isinstance(result["rows"][0], Mapping) else 0
    return table_summary(result["rows"], qc, ncols, "read" if n == 1 else "written")


def _step_view(f: Mapping, n: int) -> dict:
    rec = _step_ok(f, n)
    stale = rec is None and _step_record(f.get("ticks"), n) is not None
    runs = f.get("step_runs")
    title, flag = PHASE0_STEPS[n - 1]
    run = _run_view(runs.get(str(n)) if isinstance(runs, Mapping) else None,
                    f.get("now_iso"), n) or {}
    return {"n": n, "title": title, "flag": flag, "done": rec is not None, "stale": stale,
            "progress": run.get("progress"), "running_s": run.get("running_s"),
            "summary": _step_summary(f, n, run),
            "usual_s": run.get("usual_s") or USUAL_S.get(str(n)),
            "by": _text(rec.get("done_by")) if rec else None,
            "person": _text(rec.get("note")) if rec else run.get("person"),
            "at": rec.get("done_at") if rec else None,
            "state": run.get("state"), "detail": run.get("detail"), "error": run.get("error"),
            "result": run.get("result"), "issued_by": run.get("issued_by"),
            "issued_at": run.get("issued_at")}


def _done(item_list) -> dict[int, bool]:
    return {i["item"]: bool(i["done"]) for i in item_list}


def control_gate(item_list: list[dict], control_enabled: bool) -> tuple[bool, int | None]:
    """``(True, None)`` when ``control_enabled`` and every ``CONTROL_ITEMS``
    item is done; else ``(False, the first failing CONTROL_ITEMS item)``, or
    ``(False, None)`` when only the switch is off."""
    done = _done(item_list)
    failing = next((n for n in CONTROL_ITEMS if not done.get(n, False)), None)
    if control_enabled is True and failing is None:
        return True, None
    return False, failing


def trial_allowed(item_list) -> bool:
    """The supervised trial needs items 1–8 done."""
    done = _done(item_list)
    return all(done.get(n, False) for n in TRIAL_ITEMS)
