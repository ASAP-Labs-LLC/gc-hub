"""Phase 0 for the GC Hub macro (v9.5, spec §28), at the GC PC with a person
there: ``python -m gc_agent.chemstation.macroprobe OP``. Stdlib only.

Read-only ops need no flag; anything that changes ChemStation or its files
needs ``--i-am-at-the-pc``. Every op says in plain words what it did and
what it sent, names the mode, and adds its output to the record file
(``gchub-phase0-record.txt`` beside the mailbox) so nothing is lost."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime

from . import cmdbuild as cb
from . import macroinstall as mi
from . import macrolink as ml
from .cmdline import CmdError

AT_PC = "--i-am-at-the-pc"
READS = ("--locate", "--stage", "--status", "--ping", "--read-table")
CHANGES = ("--write-test-table", "--run-test", "--stop", "--restore-table", "--stop-macro",
           "--install", "--uninstall")
OPS = READS + CHANGES
FLAGS = (AT_PC, "--no-follow")
OPTS = {"--mode": "direct", "--minutes": "60", "--qc-name": "AF26", "--method": None,
        "--instrument": "1", "--inst-name": None, "--mailbox": None}
RECORD = "gchub-phase0-record.txt"
FOLLOW_S = 3 * 3600          # --run-test follows the log at most this long
PING_EVERY_S = 300           # ... and pings the macro this often (renews the probe's limit)
USAGE = """usage: python -m gc_agent.chemstation.macroprobe OP [--i-am-at-the-pc] [options]
Read-only (no flag):
  --locate            where ChemStation is, user.mac as it is, and what --install would change
  --stage             put the probe copy of gchub.mac beside the mailbox (not in CORE, user.mac
                      untouched) and the line to paste into ChemStation's command line on the
                      clipboard
  --status            the macro's heartbeat: age, count, processor, mode, time limit
  --ping              three round trips: an empty file, (1 = 1), and a read that must fail
  --read-table        ChemStation's sequence table, read back through the macro (idle GC only)
With someone at the GC (--i-am-at-the-pc):
  --write-test-table  keep the lab's table, write the 2-line test table, read it back
  --run-test          RunSequence on the test table, then follow ChemStation's log until it
                      stops by itself, pinging the macro every 5 min (which also renews the
                      probe's time limit); --no-follow: return once it starts
  --stop              StopMethod; after the test table, put the lab's table back
  --restore-table     put the lab's table back
  --stop-macro        ask the macro to stop (the stop file in the mailbox)
  --install / --uninstall   the real installer (after phase 0 passes)
options: --mode direct|cp  --minutes 60 (--stage's time limit)  --qc-name AF26
  --method SIMDISTB.M  --instrument 1  --inst-name D7096  --mailbox <folder>"""


def agent_version():
    """The agent's version (its VERSION file), else "dev"."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        with open(os.path.join(here, "VERSION"), encoding="utf-8") as fh:
            v = fh.readline().strip()
    except OSError:
        return "dev"
    return v if mi.VERSION_RE.fullmatch(v or "") else "dev"


def set_clipboard(text):
    """The text on Windows' clipboard (clip.exe); False when it can't."""
    if os.name != "nt":
        return False
    import subprocess
    try:
        r = subprocess.run(["clip.exe"], input=text.encode("ascii"), timeout=10)
    except (OSError, subprocess.SubprocessError, UnicodeEncodeError):
        return False
    return r.returncode == 0


def _args(argv):
    ops = [a for a in argv if a in OPS]
    opts = dict(OPTS)
    rest = [a for a in argv if a not in OPS and a not in FLAGS]
    while rest:
        k = rest.pop(0)
        if k not in opts or not rest:
            return None
        opts[k] = rest.pop(0)
    if len(ops) != 1 or opts["--mode"] not in ml.MODES or not opts["--instrument"].isdigit() \
            or not opts["--minutes"].isdigit():
        return None
    return ops[0], AT_PC in argv, "--no-follow" in argv, opts


class _Out:
    """Prints and keeps every line for the record file."""

    def __init__(self, out):
        self.out, self.lines = out, []

    def __call__(self, s=""):
        self.out.write(s + "\n")
        self.lines.append(s)


def _record(path, argv, lines, clock):
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("=== %s  macroprobe %s\n" % (
                datetime.fromtimestamp(clock()).strftime("%Y-%m-%d %H:%M:%S"), " ".join(argv)))
            fh.write("\n".join(lines) + "\n\n")
    except OSError:
        pass


def main(argv=None, out=None, link_for=None, log_path=None, clock=time.time, sleep=time.sleep,
         mailbox=None, cs_mailbox=None, clipboard=None, locate_fn=None, record=None, env=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    say = _Out(out or sys.stdout)
    parsed = _args(argv)
    if parsed is None:
        say(USAGE)
        return 2
    op, at_pc, no_follow, opts = parsed
    if op in CHANGES and not at_pc:
        say("%s changes ChemStation or its files: run it with %s, with someone at the GC."
            % (op, AT_PC))
        return 2
    box = opts["--mailbox"] or mailbox or ml.default_mailbox(env)
    record = record or os.path.join(os.path.dirname(box.rstrip("\\/")), RECORD)
    try:
        return _run(op, opts, no_follow, say, box, cs_mailbox or box, link_for, log_path, clock,
                    sleep, clipboard or set_clipboard, locate_fn, at_pc)
    finally:
        _record(record, argv, say.lines, clock)


def _run(op, opts, no_follow, say, box, cs_box, link_for, log_path, clock, sleep, clipboard,
         locate_fn, at_pc):
    mode = opts["--mode"]
    say("GC Hub macro phase 0: %s (mode %s, mailbox %s)" % (op, ml.MODES[mode], box))
    if op in ("--locate", "--install", "--uninstall"):
        return _installer(op, say, box, cs_box, locate_fn)
    if op == "--stage":
        return _stage(say, box, cs_box, int(opts["--minutes"]), clipboard, link_for, clock)
    consent = True                    # the person runs it at the PC (changes need the flag)
    sent = []
    link = (link_for or (lambda c, m: ml.MacroLink(box, consent_fn=lambda: c, clock=clock,
                                                   sleep=sleep, mode=m)))(consent, mode)
    link.on_sent = sent.append
    try:
        if op == "--status":
            return _status(say, link)
        if op == "--stop-macro":
            return _stop_macro(say, link, clock, sleep)
        if op == "--ping":
            return _ping(say, link, sent)
        return _table_op(op, opts, no_follow, say, link, sent, log_path, clock, sleep)
    except (CmdError, _Refused) as exc:
        _say_sent(say, sent)
        say("Stopped: %s." % exc.reason)
        return 1
    except KeyboardInterrupt:
        _say_sent(say, sent)
        say(_interrupted_words(link.in_flight))
        return 1


def _interrupted_words(in_flight):
    """Review A4: what Ctrl+C left behind, as it really is."""
    if in_flight == "taken-back":
        return ("Stopped (Ctrl+C) while waiting for the macro. The command file was taken back "
                "before the macro took it, so it never runs.")
    if in_flight == "claimed":
        return ("Stopped (Ctrl+C) while waiting, but the macro had already taken the command: it "
                "may have run. Check ChemStation at the PC (and --read-table once it is idle).")
    return ("Stopped (Ctrl+C) between commands: no command was waiting at that moment. ChemStation "
            "goes on as it was.")


class _Refused(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _say_sent(say, sent):
    """What went to the macro: every command, and the readbacks counted."""
    reads = [s for s in sent if not s["commands"]]
    for s in sent:
        for c in s["commands"]:
            say("  sent: %s  (mode %s, round trip %.1f s)" % (c, s["mode"], s["seconds"]))
    if reads:
        say("  sent %d readback line(s) in %d file(s), %.1f s in all (mode %s)" % (
            sum(s["lines"] for s in reads), len(reads), sum(s["seconds"] for s in reads),
            reads[-1]["mode"]))
    del sent[:]


# ── installer ────────────────────────────────────────────────────────────
def _installer(op, say, box, cs_box, locate_fn):
    found = (locate_fn or mi.locate)()
    for ln in found.lines():
        say(ln)
    if op == "--locate":
        say("")
        say("What --install would do:")
        for ln in mi.dry_run(found, cs_box, version=agent_version()):
            say("  " + ln)
        say("Nothing was changed.")
        return 1 if found.problem else 0
    try:
        if op == "--install":
            r = mi.install(found, cs_box, version=agent_version(),
                           local_mailbox=box if os.path.isabs(box) else None)
        else:
            r = mi.uninstall(found)
    except mi.InstallError as exc:
        say("Refused: %s. Nothing was changed." % exc.reason)
        return 1
    except OSError as exc:
        say("Failed: %s. Check user.mac and gchub.mac in %s by hand." % (exc, found.core))
        return 1
    for ln in r.lines:
        say(ln)
    return 0


# ── stage, status, ping, stop ────────────────────────────────────────────
def _stage(say, box, cs_box, minutes, clipboard, link_for, clock):
    parent_cs = cs_box.rstrip("\\").rsplit("\\", 1)[0]
    try:
        mi.mailbox_ok(parent_cs)
        data = mi.render_macro(cs_box, kind="probe", max_minutes=minutes, version=agent_version())
    except mi.InstallError as exc:
        say("Refused: %s. Nothing was written." % exc.reason)
        return 1
    os.makedirs(box, exist_ok=True)
    local = os.path.join(os.path.dirname(box.rstrip("\\/")), mi.PROBE_NAME)
    with open(local, "wb") as fh:
        fh.write(data)
    line = 'Macro "%s\\%s", go' % (parent_cs, mi.PROBE_NAME)
    say("Wrote the probe copy of the GC Hub macro: %s (%d bytes; time limit %d min, renewed by "
        "every command; mailbox %s)." % (local, len(data), minutes, cs_box))
    say("Not copied into ChemStation's CORE folder, and user.mac is untouched: nothing was "
        "changed in ChemStation.")
    on_clip = clipboard(line)
    say("")
    if on_clip:
        say("The line below is on the clipboard:")
    else:
        say("Copy this line (the clipboard couldn't be set):")
    say("    " + line)
    say("At ChemStation (idle: no run, no sequence):")
    say("  1. Click in ChemStation's command line, the white box at the bottom of its window")
    say("     (if it isn't there: View, then Command Line).")
    say("  2. Paste it (Ctrl+V) and press Enter, once.")
    say("  3. Copy the message line's exact words. Expected: GC Hub macro started (probe) - "
        "mailbox %s" % cs_box)
    say("  4. Then run --status.")
    link = (link_for or (lambda c, m: ml.MacroLink(box, clock=clock)))(True, "direct")
    if link.status()[0] == "ok":
        say("The macro is already running: pasting the line again does nothing.")
    return 0


def _status(say, link):
    state, why = link.status()
    if state != "ok":
        say("The GC Hub macro isn't running in ChemStation: %s." % why)
        return 1
    hb = link.heartbeat()
    say("The GC Hub macro is running: heartbeat %.1f s old, beat %d, in processor %s, kind %s, "
        "version %s." % (hb.age, hb.counter or 0, hb.cp, hb.kind, hb.version))
    say("ChemStation's InstName: %s. Last mode used: %s. Processors: %s."
        % (hb.inst_name, hb.mode, ", ".join(hb.cps)))
    if hb.deadline and hb.cs_time:
        say("Probe time limit: ends by itself in %d min unless a command renews it."
            % max(0, (hb.deadline - hb.cs_time) // 60))
    else:
        say("No time limit (an installed copy).")
    return 0


def _ping(say, link, sent):
    secs = link.ping()
    say("1. An empty command file there and back: %.1f s (nothing ran in ChemStation)." % secs)
    t0 = link.clock()
    got = link.ask([cb.compare_probe(1)])
    say("2. Read (1 = 1): %r, %.1f s." % (got[0], link.clock() - t0))
    t0 = link.clock()
    bad = cb.cell(200, "SampleName")
    got = link.ask([bad], tolerant=True)
    took = link.clock() - t0
    try:
        link.ask([bad])
        say("3. Read row 200 of the sequence table (should fail): ChemStation gave no error, it "
            "answered %r (%.1f s)." % (got[0], took))
    except CmdError as exc:
        say("3. Read row 200 of the sequence table (should fail): the error came back, %.1f s: %s"
            % (took, exc.reason))
    _say_sent(say, sent)
    say("Mode DIRECT for reads (reads always run in the macro's own processor).")
    return 0


def _stop_macro(say, link, clock, sleep):
    state, why = link.status()
    if state != "ok":
        say("The GC Hub macro isn't running in ChemStation (%s); no stop file was written." % why)
        return 1
    path = os.path.join(link.mailbox, ml.STOP)
    with open(path, "w") as fh:
        fh.write("stop\r\n")
    say("Wrote the stop file %s." % path)
    deadline = clock() + 15
    while clock() < deadline:
        state, why = link.status()
        if state != "ok":
            stop = link.stopped()
            say("The macro stopped (its stopped.txt says: %s)." % (stop[0] if stop else why))
            say("Check ChemStation: menus, the command line and a method load must work as usual.")
            return 0
        sleep(0.5)
    say("The macro didn't stop within 15 s; type GCHubStop in ChemStation's command line.")
    return 1


# ── the sequence table (phase0's own functions over the macro) ───────────
def _table_op(op, opts, no_follow, say, link, sent, log_path, clock, sleep):
    from . import phase0, seqtable
    from .cmdline import _log_state, _say_table
    qc = opts["--qc-name"]
    state, why = link.status()
    if state != "ok":
        raise _Refused(ml.NOT_RUNNING % why)

    def expected_inst():
        if opts["--inst-name"]:
            return opts["--inst-name"]
        from . import corelog
        return corelog.inst_name(int(opts["--instrument"])) or link.find().inst_name

    try:
        st, why = _log_state(log_path, opts["--instrument"])
        if st is None:
            say(why + ". Nothing was sent.")
            return 1
        say("ChemStation's log: %s, sequence %s." % (
            st.acq_status or "no state yet", {1: "on", 0: "off"}.get(st.sequence_on, "not shown yet")))
        if op == "--read-table":
            if not phase0.idle(st):
                say(phase0.NOT_IDLE + ".")
                return 1
            t = phase0.read_table(link)
            _say_table(say, t)
            _say_sent(say, sent)
            say("Only read: nothing in ChemStation was changed.")
            return 1 if t["missing_columns"] or t.get("uncopyable") else 0
        if op == "--stop":
            test = st.sequence_on == 1 and phase0.is_test_table(link, qc)
            link.send(cb.stop_method())
            _say_sent(say, sent)
            say("StopMethod: the run and the sequence stop.")
            if not test:
                return 0
            deadline = clock() + 120
            while st is None or st.sequence_on == 1:
                if clock() >= deadline:
                    say("The log still shows the sequence on: run --restore-table when it is off.")
                    return 1
                sleep(2)
                st, _w = _log_state(log_path, opts["--instrument"])
            op = "--restore-table"
        if op == "--restore-table":
            if not phase0.idle(st):
                say(phase0.NOT_IDLE + ".")
                return 1
            n = phase0.restore(link, expected_inst())
            _say_sent(say, sent)
            say("Put the lab's table back: %d rows, read back and compared." % n)
            return 0
        if not phase0.idle(st):
            say(phase0.NOT_IDLE + ".")
            return 1
        if op == "--write-test-table":
            method = opts["--method"] or link.ask([cb.var("_MethFile$")])[0].strip()
            _rows, kept = phase0.write_test(link, qc, method, expected_inst(),
                                            stamp=datetime.fromtimestamp(clock()))
            _say_sent(say, sent)
            say(kept)
            say("Wrote the test table and read it back: row 1 vial 1 Blank, row 2 vial 2 %s "
                "(method %s). Nothing was run, and no sequence file was saved." % (qc, method))
            return 0
        # --run-test
        if not phase0.is_test_table(link, qc):
            say("ChemStation's table isn't the test table: run --write-test-table first. "
                "Nothing was sent.")
            return 1
        seqtable.check_second_table(link)
        seqtable.check_ready(link, expected_inst())
        names = phase0.fresh_test_files(link, datetime.fromtimestamp(clock()))
        say("New data-file names for this run: %s." % ", ".join(names))
        seqtable.check_ready(link, expected_inst())
        _say_sent(say, sent)
        link.send(cb.run_sequence())
        _say_sent(say, sent)
        return _follow(say, link, opts, log_path, clock, sleep, no_follow)
    except (seqtable.TableError, phase0.Refusal) as exc:
        _say_sent(say, sent)
        say("Stopped: %s." % exc.reason)
        return 1


def _follow(say, link, opts, log_path, clock, sleep, no_follow):
    """After RunSequence: the log until ChemStation stops by itself. Every
    ``PING_EVERY_S`` the macro's heartbeat age and an empty round trip (does the loop
    keep beating and answering during a run?); the ping also renews the
    probe's time limit, which a 40-minute test run would outlast."""
    from .cmdline import _log_state
    start = clock()
    seen, beat_at, on = None, 0.0, False
    while clock() - start < FOLLOW_S:
        st, _w = _log_state(log_path, opts["--instrument"])
        if st is not None and st.sequence_on == 1 and not on:
            on = True
            say("The log shows the sequence on (%.0f s after RunSequence)." % (clock() - start))
            if no_follow:
                return 0
        if st is not None and st.last_injection is not None and st.last_injection != seen:
            seen = st.last_injection
            say("  injected vial %s at %s (data file %s)" % (st.vial, seen.strftime("%H:%M:%S"),
                                                            getattr(st, "data_file", None)))
        if clock() >= beat_at:
            beat_at = clock() + PING_EVERY_S
            hb = link.heartbeat()
            state, why = link.status()
            if state != "ok":
                say("  the macro's heartbeat: not beating (%s)" % why)
            else:
                try:
                    took = "an empty round trip took %.1f s" % link.ping()
                except CmdError as exc:
                    took = "an empty round trip failed: %s" % exc.reason
                say("  the macro's heartbeat: %.1f s old; %s" % (hb.age, took))
        if on and st is not None and st.sequence_on == 0:
            say("The sequence is off: ChemStation stopped by itself after the test table "
                "(%.0f min after RunSequence)." % ((clock() - start) / 60))
            return 0
        if not on and clock() - start > 120:
            say("The log didn't show the sequence on within 2 min of RunSequence.")
            return 1
        sleep(5)
    say("Still on after %d h: stopped following." % (FOLLOW_S // 3600))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
