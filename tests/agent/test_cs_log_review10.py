"""v9.1 review, item 10: LogState keeps only what something reads. Its
last injection and ChemStation's start time are shown by ``--now``; the
fields nothing read (when a sequence began ending, whether its end was a
stop, the injection number) are gone."""
from __future__ import annotations

import io

from gc_agent.chemstation import corelog
from test_cs_corelog_cli import FIX


def test_no_unread_fields():
    st = corelog.LogState()
    for gone in ("seq_ending_at", "seq_end_stopped", "inj_num"):
        assert not hasattr(st, gone), gone


def test_now_shows_the_start_and_the_last_injection(tmp_path):
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes((FIX / "restart_after_crash.txt").read_bytes())
    out = io.StringIO()
    assert corelog.main(["--now", "--path", str(log), "--ini", str(tmp_path / "x.ini")], out=out) == 0
    text = out.getvalue()
    assert "ChemStation started at 2026-12-03 10:41:47" in text
    # its start-up's AcqSendIniInjMsg lines are no injection (no run since)
    assert "; no injection in the log's tail" in text


def test_now_without_a_start_in_the_tail(tmp_path):
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes((FIX / "one_run_sequence.txt").read_bytes())
    out = io.StringIO()
    corelog.main(["--now", "--path", str(log), "--ini", str(tmp_path / "x.ini")], out=out)
    assert "ChemStation started: not in the log's tail" in out.getvalue()
    assert "; last injection at 2026-11-25 12:12:58" in out.getvalue()      # its run started
