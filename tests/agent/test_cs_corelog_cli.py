"""v9.1: ``python -m gc_agent.chemstation.corelog`` (--replay / --now), the
read-only check the coordinator runs on the GC PC. It never writes."""
from __future__ import annotations

import io
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from gc_agent.chemstation import corelog

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "chemstation" / "corelog"
AGENT = Path(__file__).resolve().parents[2] / "agent"


def run(*argv):
    out = io.StringIO()
    code = corelog.main(list(argv), out=out)
    return code, out.getvalue()


def test_replay_prints_the_timeline_and_the_events():
    code, text = run("--replay", str(FIX / "hung_sequence.txt"))
    assert code == 0
    assert "   2026-10-05 14:52:12 state         - -> PRERUN" in text
    assert ("!! 2026-10-05 15:02:12 stuck         PRERUN for over 10 min during a sequence "
            "(vial 96)") in text
    assert "!! 2026-10-05 15:47:29 cs-closed     ChemStation closed unexpectedly" in text
    assert ("!! 2026-10-05 14:51:39 error         A run was stopped by an instrument error "
            "(vial 96); the sequence stopped") in text
    assert text.rstrip().endswith("3 problem event(s) (stuck, error, cs-closed)")


def test_replay_events_only_and_a_window():
    code, text = run("--replay", str(FIX / "hung_sequence.txt"), "--events",
                     "--from", "2026-10-05 15:30", "--to", "2026-10-05 15:50")
    lines = [ln for ln in text.splitlines() if ln.startswith("!!")]
    assert len(lines) == 1 and "cs-closed" in lines[0]
    assert "state" not in text.split("line(s)")[0]


def test_replay_orders_files_by_their_first_line():
    code, text = run("--replay", str(FIX / "restart_after_crash.txt"),
                     str(FIX / "one_run_sequence.txt"))
    days = [ln.split()[0] for ln in text.splitlines() if ln.startswith("   2026-")]
    assert code == 0 and days == sorted(days) and days[0] == "2026-11-25"
    bangs = [ln for ln in text.splitlines() if ln.startswith("!!")]
    assert len(bangs) == 1 and "2026-12-03 10:33:44 cs-closed" in bangs[0]


def test_replay_a_missing_file_and_a_bad_time():
    code, text = run("--replay", "/nope/HPCORELOG-ONLINE.TXT")
    assert code == 2 and "not found" in text
    try:
        run("--replay", str(FIX / "hung_sequence.txt"), "--from", "yesterday")
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("a bad --from must be refused")


def _now_files(tmp_path):
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes((FIX / "one_run_sequence.txt").read_bytes())
    ini = tmp_path / "ChemStation.ini"
    ini.write_bytes("[PCS,1]\r\nInstName=D7096\r\n".encode("utf-16"))
    return log, ini


def test_now_says_so_when_chemstation_is_not_running(tmp_path, monkeypatch):
    # --now reads the real process list: on a PC without ChemStation (GitHub's
    # Windows runners) it must say so, never "ok". The list is faked here so
    # the answer doesn't depend on the machine running the test.
    monkeypatch.setattr(corelog, "chemstation_running", lambda names=None: False)
    log, ini = _now_files(tmp_path)
    code, text = run("--now", "--path", str(log), "--ini", str(ini))
    assert code == 0
    assert '"bridge": "no-chemstation"' in text and "ChemStation is not running" in text
    assert '"bridge": "ok"' not in text


def test_now_reports_the_live_state(tmp_path, monkeypatch):
    monkeypatch.setattr(corelog, "chemstation_running", lambda names=None: True)
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes((FIX / "one_run_sequence.txt").read_bytes())
    ini = tmp_path / "ChemStation.ini"
    ini.write_bytes("[PCS,1]\r\nInstName=D7096\r\n".encode("utf-16"))
    code, text = run("--now", "--path", str(log), "--ini", str(ini))
    assert code == 0
    assert '"bridge": "ok"' in text and '"service": "log"' in text
    assert '"inst_name": "D7096"' in text and '"acq_status": "PRERUN"' in text
    assert "ChemStation PRERUN since 2026-11-25 12:31:32.352000 (Ready: no sequence)" in text


def test_now_without_the_log(tmp_path):
    code, text = run("--now", "--path", str(tmp_path / "nope.TXT"),
                     "--ini", str(tmp_path / "none.ini"))
    assert code == 2 and "ChemStation's log isn't there" in text


def test_the_cli_writes_nothing(tmp_path):
    """Run as on the GC PC (python -B -m ...) from an empty folder: the folder
    and the fixtures are left exactly as they were."""
    before = {p.name: p.stat().st_mtime_ns for p in FIX.iterdir()}
    env = dict(os.environ, PYTHONPATH=str(AGENT))
    out = subprocess.run([sys.executable, "-B", "-m", "gc_agent.chemstation.corelog", "--replay",
                          str(FIX / "one_run_sequence.txt"), "--events"],
                         cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "0 problem event(s)" in out.stdout
    assert list(tmp_path.iterdir()) == []
    assert {p.name: p.stat().st_mtime_ns for p in FIX.iterdir()} == before


def test_iter_lines_reads_a_file_in_pieces():
    from test_cs_corelog_parse import lines_of
    whole = list(corelog.iter_lines(str(FIX / "one_run_sequence.txt")))
    small = list(corelog.iter_lines(str(FIX / "one_run_sequence.txt"), chunk=1000))
    assert whole == small == lines_of("one_run_sequence.txt") and len(whole) > 500
    assert isinstance(whole[0].at, datetime)
