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
  including 12-03 10:41 (the phase 0 probe's crash), and 18 normal closes.
* No ERROR lasted over a minute.

Spec §24 names "2026-09-25 NOTREADY" and "2026-11-05 PRERUN" as the known
stuck periods. Both were idle, so its own rule ("with no sequence on ...
never stuck") keeps them quiet, and they are pinned as NOT raised: on 11-05
the sequence finished at 06:26:11 and ChemStation sat ready (PRERUN,
_SEQUENCEON==0) until a new sequence began on 11-10 15:32; on 09-25 the
sequence had been stopped by a person on 09-23 10:21, and the GC went
NOTREADY at 01:23 (a severe error at 01:28) with no sequence. The stats
script behind §24's table read _SEQUENCEON at the END of each period (its
sort puts a same-millisecond _SEQUENCEON==1, logged as the next sequence
started, before the state line), so both were counted as "during a
sequence"."""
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
UNEXPECTED = ["2026-06-10 09:58:37", "2026-06-29 14:43:25", "2026-10-05 15:49:39",
              "2026-10-26 10:43:38", "2026-10-26 13:49:51", "2026-10-26 16:46:32",
              "2026-12-03 10:41:47"]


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


def test_closes_and_no_errors(problems):
    closed = [e for e in problems if e["kind"] == "cs-closed"]
    assert [at(e) for e in closed if "unexpectedly" in e["detail"]] == UNEXPECTED
    assert len([e for e in closed if e["detail"] == "ChemStation was closed"]) == 18
    assert [e for e in problems if e["kind"] == "error"] == []
