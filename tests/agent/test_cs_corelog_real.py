"""v9.1 (spec §24 "Verification on GC-2", item 2): replay six months of
GC-2's real log through the rules. Runs only when ``GC_CORELOG_DIR`` names a
folder holding a COPY of ``HPCORELOG-ONLINE.TXT`` and its ``.bak`` files
(never ChemStation's own TEMP folder: tests read copies only).

What the rules find (2026-06-09 .. 2026-12-03 11:00):

* 7 stuck periods, every one during a sequence: a sequence started while the
  GC was not ready (06-29, 09-21, 10-26 x2), a sequence whose end never
  finished, so ChemStation sat in PRERUN until it was killed (10-05), and
  10-26's troubleshooting (PRERUN twice).
* 7 unexpected closes (no normal shutdown lines before the next start),
  timed at the session's last log line, including 12-03 10:33:44 (found
  at the 10:41:47 restart: the phase 0 probe's crash), and 18 normal closes.
* 25 aborted runs (``error``): 19 stopped by an instrument error
  (``ACQ_RUNREPLY_SEVEREERROR``), 17 of them ending a running sequence
  (10-05 14:51 began the hung sequence) and 2 with no sequence on (09-25
  01:28, after which the GC sat idle 111 h, and 10-28 14:42); and 6 a person
  stopped at the PC (the hub sends no alert for those). Aborts less than a minute apart count once (08-12 11:17-11:19:
  three tries in a row). No ERROR state lasted over a minute.

Spec §24 first named "2026-09-25 NOTREADY" and "2026-11-05 PRERUN" as
stuck periods (corrected since). Both were idle, so "with no sequence on ...
never stuck" keeps them quiet, and they are pinned as NOT stuck: on 11-05
the sequence ended normally (bStopReq=1 after the last vial, 06:25:59) and
ChemStation sat ready (PRERUN, _SEQUENCEON==0) until a new sequence began
on 11-10 15:32. On 09-25 no sequence ran: a person had stopped it on 09-23
(ended 10:21:55, SEQFINISHED 10:21:56); at 01:28:08 an instrument error
aborted a run left armed since (ChemStation logged "METHDONE, No Seq On";
its engine then logged a second RC_ERROR/end, still holding the 09-23 stop
request), and the GC sat idle 111 h. That abort is pinned above, without
"the sequence stopped" (fixture idle_abort.txt). The quick stats behind §24's first table kept
the last _SEQUENCEON read (its sort put a same-millisecond _SEQUENCEON==1,
logged as the next sequence started, before the state line)."""
from __future__ import annotations

import glob
import io
import os
from datetime import datetime

import pytest

from gc_agent.chemstation import corelog

DIR = os.environ.get("GC_CORELOG_DIR", "")
FILES = sorted(glob.glob(os.path.join(DIR, corelog.LOG_NAME + "*"))) if DIR else []

pytestmark = [
    pytest.mark.skipif(not FILES, reason="set GC_CORELOG_DIR to a folder with a copy of GC-2's "
                                         "HPCORELOG-ONLINE.TXT and its .bak files"),
    pytest.mark.skipif(os.path.abspath(DIR).lower().startswith(("c:\\chem32", "c:/chem32")),
                       reason="GC_CORELOG_DIR is ChemStation's own folder: copy the logs first"),
]

START, END = datetime(2026, 6, 9), datetime(2026, 12, 3, 11, 0)
STUCK = [("2026-06-29 14:24:06", "NOTREADY"), ("2026-09-21 18:55:43", "NOTREADY"),
         ("2026-10-05 15:02:12", "PRERUN"), ("2026-10-26 13:35:13", "NOTREADY"),
         ("2026-10-26 14:05:52", "NOTREADY"), ("2026-10-26 14:18:46", "PRERUN"),
         ("2026-10-26 14:33:23", "PRERUN")]
ABORTS = [("2026-06-29 14:10:06", "i"), ("2026-08-10 17:19:17", "i"), ("2026-08-12 11:17:59", "i"),
          ("2026-09-11 10:15:09", "p"), ("2026-09-16 13:21:43", "i"), ("2026-09-16 16:20:43", "i"),
          ("2026-09-21 19:01:39", "i"), ("2026-09-22 09:17:19", "i"), ("2026-09-23 10:21:44", "p"),
          ("2026-09-25 01:28:08", "i"), ("2026-10-05 14:51:39", "i"), ("2026-10-07 16:40:25", "i"),
          ("2026-10-08 12:27:40", "i"), ("2026-10-08 14:50:26", "p"), ("2026-10-09 13:52:17", "p"),
          ("2026-10-09 15:47:15", "i"), ("2026-10-14 17:47:10", "i"), ("2026-10-26 13:24:14", "i"),
          ("2026-10-26 13:55:06", "i"), ("2026-10-26 16:54:45", "i"), ("2026-10-28 02:15:21", "i"),
          ("2026-10-28 13:38:15", "p"), ("2026-10-28 14:21:19", "p"), ("2026-10-28 14:42:34", "i"),
          ("2026-10-28 16:16:02", "i")]
UNEXPECTED = ["2026-06-10 09:45:01", "2026-06-29 14:43:18", "2026-10-05 15:47:29",   # last lines
              "2026-10-26 10:33:18", "2026-10-26 13:48:41", "2026-10-26 16:44:38",
              "2026-12-03 10:33:44"]


@pytest.fixture(scope="module")
def problems():
    return corelog.replay(FILES, START, END, out=io.StringIO(), events_only=True)


def at(e):
    return e["at"].strftime("%Y-%m-%d %H:%M:%S")


def test_the_stuck_periods(problems):
    assert [(at(e), e["to"]) for e in problems if e["kind"] == "stuck"] == STUCK


def test_none_while_idle_spec_s_two_named_periods_were_idle(problems):
    days = {e["at"].date().isoformat() for e in problems if e["kind"] == "stuck"}
    assert "2026-09-25" not in days and "2026-11-05" not in days


def test_closes(problems):
    closed = [e for e in problems if e["kind"] == "cs-closed"]
    assert [at(e) for e in closed if "unexpectedly" in e["detail"]] == UNEXPECTED
    assert len([e for e in closed if e["detail"] == "ChemStation was closed"]) == 18


def test_aborted_runs(problems):
    got = [(at(e), "i" if e["detail"].startswith("A run was stopped by an instrument error")
            else "p" if e["detail"].startswith("A run was stopped at the PC") else e["detail"])
           for e in problems if e["kind"] == "error"]
    assert got == ABORTS and len(got) == 25
    # "the sequence stopped" only while one ran: on 09-25 and 10-28 14:42 a run
    # armed after the sequence ended was aborted (ChemStation: "No Seq On")
    no_seq = [at(e) for e in problems if e["kind"] == "error"
              and not e["detail"].endswith("; the sequence stopped")]
    assert no_seq == ["2026-09-25 01:28:08", "2026-10-28 14:42:34"]
