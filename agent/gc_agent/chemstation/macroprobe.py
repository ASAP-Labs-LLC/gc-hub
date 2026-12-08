"""Phase 0 for the GC Hub macro (v9.5, spec §28), at the GC PC with a person
there: ``python -m gc_agent.chemstation.macroprobe OP``. Stdlib only.

Read-only ops need no flag; anything that changes ChemStation or its files
needs ``--i-am-at-the-pc``, and the real installer its own flag,
``--yes-install-into-chemstation``. Every op says in plain words what it did
and what it sent, names the mode, and adds its output to the record file
(``gchub-phase0-record.txt`` beside the mailbox) so nothing is lost."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime

from . import cmdbuild as cb
from . import macroinstall as mi
from . import macrolink as ml
from .cmderrors import CmdError

AT_PC = "--i-am-at-the-pc"
INSTALL_FLAG = "--yes-install-into-chemstation"
READS = ("--locate", "--stage", "--status", "--ping", "--read-table", "--ready", "--windows",
         "--bench",
         "--read-shapes")
CHANGES = ("--write-test-table", "--run-test", "--stop-test", "--restore-table", "--stop-macro",
           "--probe-refusal")
INSTALLS = ("--install", "--uninstall")
OPS = READS + CHANGES + INSTALLS
NEEDS_QC = ("--write-test-table", "--run-test", "--stop-test")
FLAGS = (AT_PC, INSTALL_FLAG, "--no-follow", "--absent", "--broken")
# --stage --broken: one macro the load check must refuse (an If with no EndIf), first in the file,
# so ChemStation rejects the whole file and the start block's On Error prints its one line
BROKEN = ("Name GCHubBrokenProbe\r\n"
          "  ! deliberately broken (phase 0's --stage --broken): an If with no EndIf\r\n"
          "  If 1 = 1 Then\r\n"
          "EndMacro\r\n\r\n").encode("ascii")
# --mode: the product's default, cp (stage-2 review); --encoding: phase 0 tries both (GC-2
# writes UTF-16 LE; whether its Input # reads ANSI isn't known)
OPTS = {"--mode": "cp", "--minutes": "60", "--qc-name": None, "--method": None,
        "--instrument": "1", "--inst-name": None, "--mailbox": None,
        "--encoding": "utf-16-le"}
CLOSE_WINDOWS = ("First close every ChemStation window you opened (Sequence Table, Method "
                 "dialogs, ...) with Cancel: a Sequence Table window left open and then OK'd "
                 "would write its own table over the lab's.")
# review B2: lines the macro must refuse, each in a file of its own; harmless even if one ran
# (a print on the message line, or a read)
REFUSAL_PROBES = (
    ("a verb it doesn't run", "C", 'Print "GCHUB REFUSAL PROBE 1 - MUST NEVER SHOW"'),
    ("a name outside quotes", "Q", 'TabText$(_SEQUENCE[1], "SeqTable1", 1, "SampleName") + _InstName$'),
    ("a statement separator", "Q", 'ACQSTATUS$; Print "GCHUB REFUSAL PROBE 3 - MUST NEVER SHOW"'),
    ("a line over 207 characters", "Q",
     'TabText$(_SEQUENCE[1], "SeqTable1", 1, "%s")' % ("x" * 180)),
    ("a label mark", "C", 'GCHubProbe: Print "GCHUB REFUSAL PROBE 5 - MUST NEVER SHOW"'),
)
RECORD = "gchub-phase0-record.txt"
FOLLOW_S = 3 * 3600          # --run-test follows the log at most this long
PING_EVERY_S = 300           # ... and pings the macro this often (renews the probe's limit)
USAGE = """usage: python -m gc_agent.chemstation.macroprobe OP [flag] [options]
Read-only (no flag):
  --locate            where ChemStation is, user.mac as it is, and what --install would change
  --stage             only while no loop may be alive and the log shows ChemStation idle: the
                      probe copy of gchub.mac and the start file (user.mac's GC Hub block,
                      pointed at the probe) beside the mailbox (not in CORE, user.mac
                      untouched), and the line to paste on the clipboard; --absent: the same
                      with the probe renamed away; --broken: with a deliberately broken probe
  --status            the macro's heartbeat: age, count, processor, mode, time limit
  --ping              three round trips: an empty file, GCHubEq(1, 1), and a read that must fail
  --bench             where a read line's time goes (idle GC only, read only): files of 25, 75
                      and 150 reads ("1", a TabVal, a TabText$), and the same lines refused
                      after the macro's first check (nothing runs), timed; per line and per file
  --read-shapes       every read shape the product uses, each in a command file of its own,
                      pass or fail with the value or ChemStation's words (idle GC only)
  --ready             whether ChemStation may start a sequence now, guard by guard
  --windows           ChemStation's (chemmain.exe's) top-level windows: title, class, visible,
                      enabled, owner, and whether the rule lets a write or a run go ahead
  --read-table        ChemStation's sequence table, read back through the macro (idle GC only)
With someone at the GC (--i-am-at-the-pc):
  --probe-refusal     lines the macro must refuse, raw: each must come back refused
  --write-test-table  keep the lab's table, write the 2-line test table, read it back
  --run-test          asks for the QC name to be typed (anything else, or no answer: not
                      started), then RunSequence on the test table and follows ChemStation's
                      log until it ends, pinging the macro every 5 min (which also renews the
                      probe's time limit); --no-follow: return once it starts
  --stop-test         StopMethod, only while the log shows a sequence on AND ChemStation's table
                      is the test table (never a lab sequence); then the lab's table back
  --restore-table     put the lab's table back
  --stop-macro        ask the macro to stop (the stop file in the mailbox)
Only after phase 0 passed (--yes-install-into-chemstation):
  --install / --uninstall   the real installer
options: --mode cp|direct (default cp, as the product)  --encoding utf-16-le|ansi (the command
  files; default utf-16-le, as ChemStation writes its own)  --minutes 60 (--stage's time limit)
  --qc-name <the QC sample's name> (needed by the test-table steps)  --method SIMDISTB.M
  --instrument 1  --inst-name D7096  --mailbox <folder>"""


def agent_version():
    """The agent's version (its VERSION file), else "dev"."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        with open(os.path.join(here, "VERSION"), encoding="utf-8") as fh:
            v = fh.readline().strip()
    except OSError:
        return "dev"
    return v if mi.VERSION_RE.fullmatch(v or "") else "dev"


def _log_state(log_path, instrument):
    """ChemStation's log read once (its tail): ``(LogState, None)`` or ``(None, why)``."""
    from . import corelog
    path = log_path or corelog.log_path(int(instrument))
    st = corelog.LogState()
    st.aborts = []                                  # the follower tells a stop from an end
    try:
        for line in corelog.LogTail(path).start():
            st.aborts.extend(c for c in st.feed(line) if c["kind"] == "abort")
    except OSError as exc:
        return None, "ChemStation's log can't be read (%s): %s" % (path, exc)
    return st, None


def _say_table(say, t):
    say("ChemStation: %s, ACQSTATUS$ %s, sequence on %s, method %s"
        % (t["inst_name"], t["acq_status"], t["sequence_on"], t["method"]))
    say("ChemStation's sequence table (_SEQUENCE[1] SeqTable1): %d rows" % t["count"])
    for i, row in enumerate(t["rows"], 1):
        say("  row %d: %s" % (i, ", ".join("%s=%s" % kv for kv in row.items())))
    say("Columns (TabColType): %s" % ", ".join("%s %s" % kv for kv in t["columns"].items()))
    for c in t["missing_columns"]:
        say("ChemStation's table has no %s column (the hub needs one)" % c)
    for c in t.get("uncopyable", []):
        say("Not read, and the lab's table can't be kept while it is there: %s" % c)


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
            or opts["--encoding"] not in ml.CMD_ENCODINGS \
            or not opts["--minutes"].isdigit():
        return None
    opts["absent"], opts["broken"] = "--absent" in argv, "--broken" in argv
    if opts["absent"] and opts["broken"]:
        return None
    return ops[0], AT_PC in argv, INSTALL_FLAG in argv, "--no-follow" in argv, opts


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
         mailbox=None, cs_mailbox=None, clipboard=None, locate_fn=None, record=None, env=None,
         input_fn=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    say = _Out(out or sys.stdout)
    parsed = _args(argv)
    if parsed is None:
        say(USAGE)
        return 2
    op, at_pc, install_ok, no_follow, opts = parsed
    if op in CHANGES and not at_pc:
        say("%s changes ChemStation or its files: run it with %s, with someone at the GC."
            % (op, AT_PC))
        return 2
    if op in INSTALLS and not install_ok:
        say("%s changes ChemStation's user.mac and CORE folder: only after phase 0 passed, and "
            "only with %s (%s is for phase 0's steps)." % (op, INSTALL_FLAG, AT_PC))
        return 2
    if op in NEEDS_QC and not opts["--qc-name"]:
        say("%s needs --qc-name with the QC sample's name exactly as the hub shows it." % op)
        return 2
    box = opts["--mailbox"] or mailbox or ml.default_mailbox(env)
    record = record or os.path.join(os.path.dirname(box.rstrip("\\/")), RECORD)
    if op == "--run-test" and not _confirm_run(say, opts["--qc-name"], input_fn or input):
        _record(record, argv, say.lines, clock)
        return 1
    try:
        return _run(op, opts, no_follow, say, box, cs_mailbox or box, link_for, log_path, clock,
                    sleep, clipboard or set_clipboard, locate_fn, at_pc)
    finally:
        _record(record, argv, say.lines, clock)


RUN_PROMPT = ("--run-test starts a REAL run of the test table: vial 1 blank, then vial 2 %s (a real "
              "QC result LEM, LabStation and the hub will see). Type the QC sample's name, %s, "
              "and press Enter to start it (anything else stops here): ")


def _confirm_run(say, qc, input_fn):
    """GC-2 on 6d0b69f (A11b): the block was pasted twice, and the queued copy would have
    started a second real run. A run starts only when the QC name is typed at the prompt;
    anything else (a pasted command line, an empty line) or the end of input refuses."""
    try:
        typed = input_fn(RUN_PROMPT % (qc, qc))
    except (EOFError, KeyboardInterrupt):
        typed = None
    if typed is not None and typed.strip() == qc:
        return True
    say("Not started: %s. Nothing was sent." % (
        "no answer was typed" if typed is None else
        "%r isn't the QC sample's name (%s)" % (typed.strip()[:60], qc)))
    return False


def _run(op, opts, no_follow, say, box, cs_box, link_for, log_path, clock, sleep, clipboard,
         locate_fn, at_pc):
    mode = opts["--mode"]
    say("GC Hub macro phase 0: %s (mode %s, encoding %s, mailbox %s)"
        % (op, ml.MODES[mode], opts["--encoding"], box))
    if op in ("--locate", "--install", "--uninstall"):
        return _installer(op, say, box, cs_box, locate_fn)
    if op == "--windows":
        return _windows(say)
    if op == "--stage":
        return _stage(say, box, cs_box, int(opts["--minutes"]), clipboard, link_for, clock,
                      opts["absent"], log_path, opts["--instrument"], opts["broken"])
    consent = True                    # the person runs it at the PC (changes need the flag)
    sent = []
    link = (link_for or (lambda c, m: ml.MacroLink(box, consent_fn=lambda: c, clock=clock,
                                                   sleep=sleep, mode=m)))(consent, mode)
    link.on_sent = sent.append
    link.cmd_encoding = opts["--encoding"]
    try:
        if op == "--status":
            return _status(say, link)
        if op == "--stop-macro":
            return _stop_macro(say, link, clock, sleep, log_path, opts["--instrument"])
        if op == "--ping":
            return _ping(say, link, sent)
        if op == "--read-shapes":
            return _read_shapes(say, link, log_path, opts["--instrument"])
        if op == "--bench":
            return _bench(say, link, log_path, opts["--instrument"], sent)
        if op == "--probe-refusal":
            return _probe_refusal(say, link)
        return _table_op(op, opts, no_follow, say, link, sent, log_path, clock, sleep)
    except (CmdError, _Refused) as exc:
        _say_sent(say, sent)
        say("Stopped: %s." % exc.reason)
        return 1
    except KeyboardInterrupt:
        _say_sent(say, sent)
        say(_interrupted_words(link.in_flight))
        return 1
    except mi.InstallError as exc:
        say("Refused: %s. Nothing was written." % exc.reason)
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
        # GC-2's A10: a file the macro took but didn't answer in time, said as it happened
        if s.get("no_answer"):
            say("  file %s: %s" % (s["seq"], s["no_answer"]))
        if s.get("retry_of"):
            say("  file %s: read again in place of %s (no answer to that one)"
                % (s["seq"], s["retry_of"]))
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
def _loop_may_live(link, st):
    """Re-review A2: a loop may still be alive (running, or stuck in a command)
    while a heartbeat file is there that no newer stopped.txt explains, unless
    ChemStation's log shows it started again after that heartbeat was written."""
    hb, stop = link.heartbeat(), link.stopped()
    if hb is None or (stop is not None and stop[1] >= hb.mtime):
        return None
    started = getattr(st, "started_at", None) if st is not None else None
    if started is not None and time.mktime(started.timetuple()) > hb.mtime:
        return None
    return hb


def _stage(say, box, cs_box, minutes, clipboard, link_for, clock, absent=False, log_path=None,
           instrument="1", broken=False):
    """The probe copy and the start file beside the mailbox, and the line to
    paste. Review A2: refused while a loop may be alive, running or stuck
    (pasting again would reload every GCHub macro under it), and unless the
    log shows ChemStation idle. Review B1: what is pasted loads the start file,
    user.mac's own GC Hub block pointed at the probe, exactly as ChemStation
    loads user.mac; --absent renames the probe away first."""
    from . import phase0
    link = (link_for or (lambda c, m: ml.MacroLink(box, clock=clock)))(True, "direct")
    st, why = _log_state(log_path, instrument)
    hb = _loop_may_live(link, st)
    if hb is not None:
        state, _why = link.status()
        if state == "ok":
            say("The GC Hub macro is running in ChemStation: nothing was staged. Loading it again "
                "now would replace every GC Hub macro under the running loop. Run --stop-macro "
                "first, then --stage once --status says \"it stopped: ...\".")
        else:
            say("The GC Hub macro's last heartbeat is %d s old and it never said it stopped: it "
                "may be stuck in a command (a run in progress), or ChemStation closed without "
                "telling it. Nothing was staged: loading it again under a stuck loop is not safe. "
                "Let ChemStation's run finish (or Abort it at ChemStation), then close and "
                "restart ChemStation, then --stage." % max(0, hb.age))
        return 1
    if st is None:
        say(why + ". Nothing was staged.")
        return 1
    if not phase0.idle(st):
        say(phase0.NOT_IDLE.replace("nothing was sent", "nothing was staged") + ".")
        return 1
    parent_cs = cs_box.rstrip("\\").rsplit("\\", 1)[0]
    probe_cs = "%s\\%s" % (parent_cs, mi.PROBE_NAME)
    try:
        start = mi.start_file(probe_cs)
        data = mi.render_macro(cs_box, kind="probe", max_minutes=minutes, version=agent_version())
    except mi.InstallError as exc:
        say("Refused: %s. Nothing was written." % exc.reason)
        return 1
    os.makedirs(box, exist_ok=True)
    folder = os.path.dirname(box.rstrip("\\/"))
    probe, away = os.path.join(folder, mi.PROBE_NAME), os.path.join(folder, mi.PROBE_NAME + ".away")
    with open(os.path.join(folder, mi.START_NAME), "wb") as fh:
        fh.write(start)
    if absent:
        if os.path.exists(probe):
            os.replace(probe, away)
        say("Renamed the probe copy away (%s): the start file must find it isn't there."
            % mi.PROBE_NAME)
        expect = "GC Hub macro not started - its macro file isn't there"
    elif broken:
        first = data.index(b"\r\nName ") + 2
        with open(probe, "wb") as fh:
            fh.write(data[:first] + BROKEN + data[first:])
        say("Wrote a deliberately BROKEN probe copy (%s): ChemStation must refuse the whole file "
            "when it loads it, and the start block must only print. Run --stage again afterwards "
            "for a good copy." % mi.PROBE_NAME)
        expect = "GC Hub macro not started - <ChemStation's own words about the error>"
    else:
        with open(probe, "wb") as fh:
            fh.write(data)
        say("Wrote the probe copy of the GC Hub macro: %s (%d bytes; time limit %d min, renewed "
            "by every command; mailbox %s)." % (probe, len(data), minutes, cs_box))
        expect = "GC Hub macro started (probe) - mailbox %s" % cs_box
    say("Wrote the start file %s: user.mac's GC Hub block, line for line, pointed at the probe "
        "copy." % os.path.join(folder, mi.START_NAME))
    say("Not copied into ChemStation's CORE folder, and user.mac is untouched: nothing was "
        "changed in ChemStation.")
    line = 'Macro "%s\\%s"' % (parent_cs, mi.START_NAME)
    on_clip = clipboard(line)
    say("")
    say("The line below is on the clipboard:" if on_clip
        else "Copy this line (the clipboard couldn't be set):")
    say("    " + line)
    say("At ChemStation (idle: no run, no sequence):")
    say("  0. " + CLOSE_WINDOWS)
    say("  1. Click in ChemStation's command line, the white box at the bottom of its window")
    say("     (if it isn't there: View, then Command Line).")
    say("  2. Paste it (Ctrl+V) and press Enter, once.")
    say("  3. Copy the message line's exact words. Expected, and nothing else:")
    say("       " + expect)
    say("  4. Then run --status.")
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
    # the quick-check of b890030: a timing run must know whether table writes go several
    # commands a file (the macro skips after a failed one) or one a file (an older macro)
    say("Batching: on (the macro skips the commands after a failed one, so table writes go "
        "up to %d commands a file)." % ml.BATCH_C if "skip" in hb.caps else
        "Batching: off (this macro doesn't say it skips the commands after a failed one: an "
        "older macro, loaded until ChemStation restarts), so table writes go one command a file.")
    if hb.skew is not None:
        say("ChemStation's Time() and the time on the heartbeat file it wrote (FileStat TIME) "
            "differ by %.0f s, as ChemStation measured it (GCHubStart compares the two to see a "
            "running loop)." % hb.skew)
    else:
        say("ChemStation's time gap isn't measured yet (the next heartbeat carries it).")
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
    say("2. Read GCHubEq(1, 1): %r, %.1f s." % (got[0], link.clock() - t0))
    say("3. If ChemStation shows a dialog for the next read, press OK and copy its words.")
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


def _probe_refusal(say, link):
    """Review B2: each forbidden line in a raw file of its own; every one must
    come back refused, and nothing may run."""
    bad = 0
    for i, (what, kind, text) in enumerate(REFUSAL_PROBES, 1):
        outcome, words = link.raw([(kind, text)])
        if outcome == "refused":
            say("%d. %s: refused, as it must (%s)." % (i, what, words))
        else:
            bad += 1
            say("%d. %s: THE MACRO RAN A LINE IT MUST REFUSE (%s). Run --stop-macro now and tell "
                "Ryan." % (i, what, words))
    if bad:
        return 1
    say("Every line was refused and nothing ran. ChemStation's message line must not show "
        "\"MUST NEVER SHOW\": check it.")
    return 0


def _windows(say):
    """GC-2 on 6d0b69f (finding 6): ChemStation's top-level windows, read only (no
    macro needed), so their titles and classes can be captured with a window open."""
    from . import cswindows
    try:
        wins = cswindows.chemstation_windows()
    except OSError as exc:
        say("ChemStation's windows couldn't be listed: %s." % exc)
        return 1
    for line in cswindows.describe(wins):
        say(line)
    say("Only read: nothing was sent to any window.")
    return 0 if cswindows.blocking(wins) is None else 1


def _ready(say, link, opts):
    """Review A1: may ChemStation start a sequence now? Each guard in turn;
    phase 0 checks they fire with ChemStation's windows open."""
    from . import seqtable
    found = link.find()
    say("ChemStation's own processor (CP): %s." % (
        "ran a no-op at once (no dialog in it)" if found.enabled else found.busy_why))
    why = link.window_why()
    say("ChemStation's windows: %s." % ("only its online main window is open, and it takes "
                                        "input" if why is None else why))
    allowed, seq_on, acq = (x.strip() for x in link.ask(
        [cb.var("StartSequenceAllowed()"), cb.var("_SequenceOn"), cb.var("ACQSTATUS$")]))
    say("StartSequenceAllowed() %s, _SequenceOn %s, ACQSTATUS$ %s." % (allowed, seq_on, acq))
    try:
        seqtable.check_ready(link, opts["--inst-name"] or found.inst_name)
    except seqtable.TableError as exc:
        say("Not ready: %s." % exc.reason)
        return 1
    say("Ready: a sequence could start now (nothing was sent that changes ChemStation).")
    return 0


SEQUENCE_ON = ("Not stopped: a sequence is running in ChemStation (its log says so). If it is "
               "the hub's block, ChemStation stops by itself after the block's QC; to stop it "
               "sooner, use Abort or Pause on the hub's run page, which need the GC Hub macro "
               "running. Stop the macro once the sequence is over.")


def _shape_read(link, expr, expect=None):
    """One read shape in a command file of its own: ``(ok, words)``."""
    try:
        got = link.ask([expr])[0]
    except CmdError as exc:
        return False, exc.reason
    if expect is not None and got != expect:
        return False, "read %r, expected %r" % (got, expect)
    return True, got


def _read_shapes(say, link, log_path, instrument):
    """GC-2's B0: every readback failed at once ("(1 = 1)" isn't a value in
    ChemStation). Each shape the product reads goes in a command file of its
    own, so one failure never hides the rest; read only, idle GC only."""
    from . import phase0
    st, why = _log_state(log_path, instrument)
    if st is None:
        say(why + ". Nothing was sent.")
        return 1
    if not phase0.idle(st):
        say(phase0.NOT_IDLE + ". Nothing was sent.")
        return 1
    state, why = link.status()
    if state != "ok":
        say("The GC Hub macro isn't running in ChemStation (%s). Nothing was sent." % why)
        return 1
    shapes = [(cb.number_probe(), "1"), (cb.compare_probe(1), "1"),
              (cb.compare_probe(2), "0")]
    shapes += [(cb.var(name), None) for name in cb.READ_VARIABLES]
    shapes += [(cb.table_dim("SeqTable1", "NumberOfRows"), None),
               (cb.table_dim("SeqTable1", "NumberOfCol"), None),
               (cb.col_name(1), None), (cb.col_type("SampleName"), None)]
    results = []
    for expr, expect in shapes:
        ok, words = _shape_read(link, expr, expect)
        results.append((expr.text, ok, words))
    rows = next((w for text, ok, w in results if ok and '"NumberOfRows"' in text), "0")
    row = 1 if rows not in ("0", "") else 0
    vial = cb.cell(row, "Vial", number=True)
    ok, words = _shape_read(link, vial)
    results.append((vial.text, ok, words))
    results.append((cb.cell(row, "SampleName", number=False).text,)
                   + _shape_read(link, cb.cell(row, "SampleName", number=False)))
    if row:                                      # a kept number's comparison needs a row
        try:
            same = cb.same_number(row, "Vial", words if ok else "0")
        except cb.BadArgument:
            results.append(('GCHubEq(TabVal(_SEQUENCE[1], "SeqTable1", %d, "Vial"), ...)' % row,
                            False, "row %d's Vial read %r, not a number the agent compares"
                            % (row, words)))
        else:
            results.append((same.text,) + _shape_read(link, same, "1" if ok else None))
    else:
        say("ChemStation's table has no row 1: the kept-number comparison isn't read.")
    say("Each read shape the product uses, in a command file of its own (row %d):" % row)
    for text, ok, words in results:
        say("%s  %s -> %s" % ("pass" if ok else "FAIL", text, words))
    failed = sum(1 for _t, ok, _w in results if not ok)
    say("All %d read shapes passed." % len(results) if not failed else
        "%d of %d read shapes failed." % (failed, len(results)))
    say("Only read: nothing in ChemStation was changed.")
    return 1 if failed else 0


BENCH_N = (25, 75, 150)
BENCH_TRIES = 2              # each file timed this many times, the quickest kept
BENCH_REFUSE = "SaveSequence"    # a line the macro refuses in its first check: nothing runs


def _bench(say, link, log_path, instrument, sent):
    """v9.5.1 (GC-2 on v9.5.0: about 55 ms a read line, 75 s to read a 60-row table):
    where a read line's time goes. For each shape and N, a file of N reads (both of the
    macro's checks, then Evaluate and Print, line by line) and the same N lines with one
    line the macro refuses at the end (its first check only: nothing runs), each the
    quickest of ``BENCH_TRIES``; an empty file's round trip is the per-file part. Read
    only, idle GC only."""
    from . import phase0
    st, why = _log_state(log_path, instrument)
    if st is None:
        say(why + ". Nothing was sent.")
        return 1
    if not phase0.idle(st):
        say(phase0.NOT_IDLE + ". Nothing was sent.")
        return 1
    state, why = link.status()
    if state != "ok":
        say("The GC Hub macro isn't running in ChemStation (%s). Nothing was sent." % why)
        return 1
    hb = link.heartbeat()
    once = hb is not None and "qonce" in getattr(hb, "caps", [])
    say("The GC Hub macro in ChemStation %s." % (
        "checks a file of reads once, line by line as it runs (v9.5.1)" if once else
        "checks every read twice, the whole file first (before v9.5.1)"))
    row = 1 if (link.ask([cb.row_count()])[0].strip() or "0") not in ("0", "") else 0
    shapes = [("a number", cb.number_probe().text),
              ("a TabVal", cb.cell(row, "Vial", number=True).text),
              ("a TabText$", cb.cell(row, "SampleName", number=False).text)]

    def timed(fn):
        best = None
        for _ in range(BENCH_TRIES):
            t0 = link.clock()
            fn()
            took = link.clock() - t0
            best = took if best is None else min(best, took)
        return best

    empty = timed(link.ping)
    say("An empty command file there and back: %.2f s (the per-file part: writing it, the "
        "macro picking it up, its answer)." % empty)
    say("%-11s %4s  %11s  %24s" % ("read", "N", "read file", "refused (its check, pass 1)"))
    per = []
    for label, text in shapes:
        full, check = {}, {}
        for n in BENCH_N:
            lines = [("Q", text)] * n
            full[n] = timed(lambda: link._roundtrip(lines, False))
            check[n] = timed(lambda: link.raw(lines + [("C", BENCH_REFUSE)]))
            say("%-11s %4d  %9.2f s  %22.2f s" % (label, n, full[n], check[n]))
        lo, hi = BENCH_N[0], BENCH_N[-1]
        line = (full[hi] - full[lo]) / (hi - lo)
        chk = (check[hi] - check[lo]) / (hi - lo)
        per.append((label, text, line, chk))
    del sent[:]                                   # the bench's own files: not listed one by one
    say("")
    for label, text, line, chk in per:
        say("%s (%s): %.1f ms per read line; its check (pass 1) %.1f ms, so %s %.1f ms"
            % (label, text, line * 1000, chk * 1000,
               "Evaluate and Print (the check itself counted once)" if once else
               "the second check, Evaluate and Print", (line - chk) * 1000))
    say("Only read: nothing in ChemStation was changed (the refused files ran nothing).")
    return 0


def _stop_macro(say, link, clock, sleep, log_path=None, instrument="1"):
    st, _why = _log_state(log_path, instrument)
    if st is not None and st.sequence_on == 1:
        say(SEQUENCE_ON)
        return 1
    state, why = link.status()
    if state != "ok":
        say("The GC Hub macro isn't running in ChemStation (%s); no stop file was written." % why)
        return 1
    path = link.stop()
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
    qc = opts["--qc-name"]
    state, why = link.status()
    if state != "ok":
        raise _Refused(ml.NOT_RUNNING % why)

    def expected_inst():
        if opts["--inst-name"]:
            return opts["--inst-name"]
        from . import corelog
        return corelog.inst_name(int(opts["--instrument"])) or link.alive().inst_name

    try:
        st, why = _log_state(log_path, opts["--instrument"])
        if st is None:
            say(why + ". Nothing was sent.")
            return 1
        say("ChemStation's log: %s, sequence %s." % (
            st.acq_status or "no state yet", {1: "on", 0: "off"}.get(st.sequence_on, "not shown yet")))
        if op == "--ready":
            return _ready(say, link, opts)
        if op == "--read-table":
            if not phase0.idle(st):
                say(phase0.NOT_IDLE + ".")
                return 1
            t0 = clock()
            t = phase0.read_table(link)
            took = clock() - t0
            _say_table(say, t)
            _say_sent(say, sent)
            say("Only read: nothing in ChemStation was changed.")
            say("The read took %.1f s. Note whether ChemStation stayed responsive meanwhile."
                % took)
            return 1 if t["missing_columns"] or t.get("uncopyable") else 0
        if op == "--stop-test":
            # review A3: never StopMethod a lab sequence
            if st.sequence_on != 1:
                say("No sequence is on in ChemStation's log: nothing to stop. Nothing was sent.")
                return 1
            if not phase0.is_test_table(link, qc):
                _say_sent(say, sent)
                say("ChemStation's table isn't the test table (with %s), so the sequence running "
                    "may be the lab's: --stop-test never stops it. Nothing was sent." % qc)
                return 1
            link.send(cb.stop_method())
            _say_sent(say, sent)
            say("StopMethod: the test run and its sequence stop.")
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
            say("--stop-test puts the lab's table back after a test run; --restore-table now.")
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
        before, _w = _log_state(log_path, opts["--instrument"])   # what was there already
        sent_at = datetime.fromtimestamp(clock())
        link.send(cb.run_sequence())
        _say_sent(say, sent)
        if not no_follow:
            say("Following ChemStation's log. Ctrl+C here only stops following (no command is "
                "waiting then); never press it while a command is being sent.")
        return _follow(say, link, opts, log_path, clock, sleep, no_follow, before, sent_at)
    except (seqtable.TableError, phase0.Refusal) as exc:
        _say_sent(say, sent)
        say("Stopped: %s." % exc.reason)
        return 1


TEST_ROWS = 2                # the test table: the blank, then the QC sample


def _follow(say, link, opts, log_path, clock, sleep, no_follow, before=None, sent_at=None):
    """After RunSequence: the log until the sequence is off. Every
    ``PING_EVERY_S`` the macro's heartbeat age and an empty round trip (does the loop
    keep beating and answering during a run?); the ping also renews the
    probe's time limit, which a 40-minute test run would outlast.

    GC-2 on 6d0b69f (findings 3 and 4): only injections after ``before`` (the log as it
    was before RunSequence) are this run's; a run's data file is the first one the log
    names at or after its injection (GC-2 logs it after), said when that line is in;
    and the end says whether it was the test table's natural end (both injections,
    no stop, no abort) or a stop, an abort, or an early end."""
    start = clock()
    seen = before.last_injection if before is not None else None
    since = sent_at or datetime.fromtimestamp(start)      # this run's aborts: from RunSequence
    runs = []                                    # [{"at", "vial", "file"}] this run's injections
    beat_at, on = 0.0, False
    while clock() - start < FOLLOW_S:
        st, _w = _log_state(log_path, opts["--instrument"])
        if st is not None and st.sequence_on == 1 and not on:
            on = True
            say("The log shows the sequence on (%.0f s after RunSequence)." % (clock() - start))
            if no_follow:
                return 0
        if st is not None and st.last_injection is not None and (
                seen is None or st.last_injection > seen):
            seen = st.last_injection
            runs.append({"at": seen, "vial": st.vial, "file": None})
            say("  injected %s at %s" % ("vial %s" % st.vial if st.vial is not None else
                                         "(vial not in the log yet)", seen.strftime("%H:%M:%S")))
        at = getattr(st, "data_file_at", None) if st is not None else None
        if runs and runs[-1]["file"] is None and at is not None and at >= runs[-1]["at"]:
            runs[-1]["file"] = st.data_file
            say("  data file %s (its line logged at %s)" % (st.data_file, at.strftime("%H:%M:%S")))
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
            return _say_end(say, st, runs, since, (clock() - start) / 60)
        if not on and clock() - start > 120:
            say("The log didn't show the sequence on within 2 min of RunSequence.")
            return 1
        sleep(5)
    say("Still on after %d h: stopped following." % (FOLLOW_S // 3600))
    return 1


def _say_end(say, st, runs, since, minutes):
    """The end line: 0 only for the test table's natural end. This run's aborts are the
    ones logged at or after RunSequence (``since``), by time, never by their place in
    the log's tail (the review of 25a9af7: the tail read moves on)."""
    n = len(runs)
    aborts = [a for a in (getattr(st, "aborts", []) or []) if a["at"] >= since]
    if aborts and aborts[-1]["cause"] != "person":
        say("The sequence is off: a run was aborted by an instrument error after %d of %d "
            "injections, %.0f min after RunSequence. Not the test table's natural end."
            % (n, TEST_ROWS, minutes))
        return 1
    if aborts or st.stop_requested:
        say("The sequence is off: it was stopped (Stop or Abort at ChemStation, or StopMethod "
            "from --stop-test) after %d of %d injections, %.0f min after RunSequence. Not the "
            "test table's natural end." % (n, TEST_ROWS, minutes))
        return 1
    if n < TEST_ROWS:
        say("The sequence is off after %d of %d injections, %.0f min after RunSequence: it "
            "ended early, with no stop or abort in the log." % (n, TEST_ROWS, minutes))
        return 1
    say("The sequence is off: ChemStation ended the test table by itself after its %d "
        "injections (%.0f min after RunSequence)." % (n, minutes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
